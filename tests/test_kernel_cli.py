"""Command-line acceptance tests for the portable experiment kernel."""
import io
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel import cli


FIXTURES = REPO / "tests" / "fixtures" / "experiment_kernel"


def fake_local_inventory():
    digest_a, digest_b = "sha256:" + "a" * 64, "sha256:" + "b" * 64
    return """targets:
  - target_id: generation_current
    kind: generation
    execution_mode: fake_local
    endpoint: http://127.0.0.1/generate
    options: {}
    capabilities: {os: linux, features: [asan, verified_no_network], revision: cap-a}
    health: {healthy: true, protocol: http, protocol_version: v1}
    deployment: {bundle_digest: %s}
  - target_id: evaluation_current
    kind: evaluation
    execution_mode: fake_local
    endpoint: http://localhost/evaluate
    options: {}
    capabilities: {os: linux, features: [asan, verified_no_network], revision: cap-b}
    health: {healthy: true, protocol: http, protocol_version: v1}
    deployment: {bundle_digest: %s}
""" % (digest_a, digest_b)


class KernelCliTests(unittest.TestCase):
    def test_validate_prints_spec_digest_and_logical_bindings_without_preflight(self):
        output = io.StringIO()
        status = cli.main(["validate", "--spec", str(FIXTURES / "experiment.yaml"),
                           "--inventory", str(FIXTURES / "inventory-a.yaml")], stdout=output)
        lines = output.getvalue().splitlines()
        self.assertEqual(status, 0)
        self.assertTrue(lines[0].startswith("spec_digest: sha256:"))
        self.assertEqual(lines[1:], ["generation: generation_current", "evaluation: evaluation_current", "training: null"])

    def test_unknown_command_or_option_returns_nonzero(self):
        for arguments in (("unknown",), ("validate", "--not-a-field", "x")):
            with self.subTest(arguments=arguments):
                errors = io.StringIO()
                self.assertNotEqual(cli.main(list(arguments), stderr=errors), 0)
                self.assertIn("error:", errors.getvalue())

    def test_run_uses_only_injected_reviewed_runtime(self):
        calls = []

        class FakeRuntime:
            def run(self):
                calls.append("run")
                return "fake-run"

            def resume(self, run_id):
                calls.append(("resume", run_id))
                return run_id

        def factory(spec, registry, args):
            calls.append((spec.experiment_id, registry.resolve("generation_current").target_id,
                          args.artifacts, args.ledger))
            return FakeRuntime()

        with tempfile.TemporaryDirectory() as directory:
            inventory = Path(directory) / "fake.yaml"
            inventory.write_text(fake_local_inventory())
            output = io.StringIO()
            status = cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"),
                               "--inventory", str(inventory), "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
                              runtime_factory=factory, stdout=output)
        self.assertEqual(status, 0)
        self.assertEqual(output.getvalue(), "run_id: fake-run\n")
        self.assertEqual(calls[-1], "run")

    def test_resume_passes_run_id_to_injected_reviewed_runtime(self):
        class FakeRuntime:
            def run(self):
                raise AssertionError("not a run")

            def resume(self, run_id):
                self.run_id = run_id
                return run_id

        runtime = FakeRuntime()
        with tempfile.TemporaryDirectory() as directory:
            inventory = Path(directory) / "fake.yaml"
            inventory.write_text(fake_local_inventory())
            output = io.StringIO()
            status = cli.main(["resume", "--run-id", "saved-run", "--inventory", str(inventory),
                               "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
                              runtime_factory=lambda spec, registry, args: runtime, stdout=output)
        self.assertEqual(status, 0)
        self.assertEqual(runtime.run_id, "saved-run")
        self.assertEqual(output.getvalue(), "run_id: saved-run\n")

    def test_stock_run_refuses_remote_inventory_without_constructing_targets(self):
        status = cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"),
                           "--inventory", str(FIXTURES / "inventory-a.yaml"),
                           "--artifacts", "artifacts", "--ledger", "ledger.sqlite"], stderr=io.StringIO())
        self.assertNotEqual(status, 0)

    def test_injected_runtime_cannot_bypass_remote_approval_gate(self):
        calls = []
        status = cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"),
                           "--inventory", str(FIXTURES / "inventory-a.yaml"),
                           "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
                          runtime_factory=lambda *args: calls.append("factory"), stderr=io.StringIO())
        self.assertNotEqual(status, 0)
        self.assertEqual(calls, [])

    def test_injected_runtime_cannot_bypass_declared_receipt_gate(self):
        source = (FIXTURES / "inventory-a.yaml").read_text().replace(
            "credential_env: KERNEL_API_TOKEN", "credential_env: KERNEL_API_TOKEN\n    approval_token_env: KERNEL_APPROVAL")
        source = source.replace("options: {workers: 2}", "options: {workers: 2}\n    approval_token_env: KERNEL_APPROVAL")
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            inventory = Path(directory) / "missing-receipt.yaml"
            inventory.write_text(source)
            status = cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"), "--inventory", str(inventory),
                               "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
                              runtime_factory=lambda *args: calls.append("factory"), stderr=io.StringIO())
        self.assertNotEqual(status, 0)
        self.assertEqual(calls, [])

    def test_injected_runtime_can_use_preflighted_remote_targets_with_approval_references(self):
        source = (FIXTURES / "inventory-a.yaml").read_text().replace(
            "credential_env: KERNEL_API_TOKEN", "credential_env: KERNEL_API_TOKEN\n    approval_token_env: KERNEL_APPROVAL")
        source = source.replace("options: {workers: 2}", "options: {workers: 2}\n    approval_token_env: KERNEL_APPROVAL")
        source = source.replace("bundle_digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                                "bundle_digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa, receipt_bundle_digest: sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        source = source.replace("bundle_digest: sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                                "bundle_digest: sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb, receipt_bundle_digest: sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")
        calls = []
        class Runtime:
            def run(self): calls.append("run"); return "approved"
        with tempfile.TemporaryDirectory() as directory:
            inventory = Path(directory) / "remote.yaml"
            inventory.write_text(source)
            self.assertEqual(cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"), "--inventory", str(inventory),
                                       "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
                                      runtime_factory=lambda *args: Runtime(), stdout=io.StringIO()), 0)
        self.assertEqual(calls, ["run"])


if __name__ == "__main__":
    unittest.main()
