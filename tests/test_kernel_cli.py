"""Command-line acceptance tests for the portable experiment kernel."""
import io
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel import cli


FIXTURES = REPO / "tests" / "fixtures" / "experiment_kernel"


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
                self.assertNotEqual(cli.main(list(arguments), stderr=io.StringIO()), 0)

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

        output = io.StringIO()
        status = cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"),
                           "--inventory", str(FIXTURES / "inventory-a.yaml"),
                           "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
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
        output = io.StringIO()
        status = cli.main(["resume", "--run-id", "saved-run", "--inventory", str(FIXTURES / "inventory-a.yaml"),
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


if __name__ == "__main__":
    unittest.main()
