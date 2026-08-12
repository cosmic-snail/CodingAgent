"""Runtime target inventory and preflight tests."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.contracts import SchemaError  # noqa: E402
from experiment_kernel.contracts import Candidate  # noqa: E402
from experiment_kernel.spec import load_experiment_spec  # noqa: E402
from experiment_kernel.targets import (  # noqa: E402
    CapabilityManifest, DeploymentBundle, DeploymentReceipt, HealthReport, TargetRegistry,
)


FIXTURES = REPO / "tests" / "fixtures" / "experiment_kernel"


class KernelTargetTests(unittest.TestCase):
    def setUp(self):
        os.environ["KERNEL_API_TOKEN"] = "not-in-inventory"
        self.spec = load_experiment_spec(FIXTURES / "experiment.yaml")

    def test_preflight_resolves_sealed_bindings_from_runtime_inventory(self):
        registry = TargetRegistry.from_inventory(FIXTURES / "inventory-a.yaml")

        bindings = registry.preflight(self.spec)

        self.assertEqual(bindings.generation.target_id, "generation_current")
        self.assertEqual(bindings.evaluation.target_id, "evaluation_current")
        self.assertEqual(bindings.generation.endpoint, "https://a.example/generate")
        self.assertEqual(bindings.generation.bundle.digest, "sha256:" + "a" * 64)
        self.assertEqual(bindings.generation.receipt.bundle_digest, "sha256:" + "a" * 64)
        with self.assertRaises((AttributeError, TypeError)):
            bindings.generation.options["x"] = "y"
        with self.assertRaises((AttributeError, TypeError)):
            bindings.generation.options["nested"]["items"].append("mutate")

    def test_inventory_is_read_once_and_does_not_change_portable_digest(self):
        reads = {"count": 0}
        original = Path.read_bytes

        def read_once(path):
            if path.name.startswith("inventory-"):
                reads["count"] += 1
            return original(path)

        Path.read_bytes = read_once
        try:
            first = TargetRegistry.from_inventory(FIXTURES / "inventory-a.yaml")
            second = TargetRegistry.from_inventory(FIXTURES / "inventory-b.yaml")
        finally:
            Path.read_bytes = original
        self.assertEqual(reads["count"], 2)
        self.assertNotEqual(first.resolve("generation_current").endpoint, second.resolve("generation_current").endpoint)
        self.assertEqual(self.spec.source_digest, load_experiment_spec(FIXTURES / "experiment.yaml").source_digest)
        candidate = Candidate.create("task-1", "v1", "model-1", "sha256:" + "f" * 64, {}, 1, b"answer", {})
        self.assertEqual(candidate.candidate_id, candidate.identity)

    def test_inventory_rejects_invalid_endpoint_ports(self):
        source = (FIXTURES / "inventory-a.yaml").read_text()
        with tempfile.TemporaryDirectory() as directory:
            for port in ("0", "bad", "99999"):
                path = Path(directory) / f"inventory-{port}.yaml"
                path.write_text(source.replace("https://a.example/generate", f"https://example.com:{port}", 1))
                with self.subTest(port=port), self.assertRaises(SchemaError):
                    TargetRegistry.from_inventory(path)

    def test_inventory_rejects_endpoint_query_fragment_and_nested_option_secrets(self):
        source = (FIXTURES / "inventory-a.yaml").read_text()
        with tempfile.TemporaryDirectory() as directory:
            for name, replacement in (
                ("query", "https://example.com?api_key=x"),
                ("fragment", "https://example.com#secret"),
                ("options-secret", "options: {workers: [ {api_key: x} ]}"),
                ("options-secret-list", "options: {token: [leaked]}"),
                ("options-nested-env", "options: {nested: {credential_env: LEAKED}}"),
            ):
                path = Path(directory) / f"inventory-{name}.yaml"
                text = source.replace("options: {model: local-a, nested: {items: [sealed]}}", replacement, 1) if name.startswith("options") else source.replace("https://a.example/generate", replacement, 1)
                path.write_text(text)
                with self.subTest(name=name), self.assertRaises(SchemaError):
                    TargetRegistry.from_inventory(path)

    def test_rejects_unknown_role_mismatch_and_unhealthy_or_stale_targets(self):
        registry = TargetRegistry.from_inventory(FIXTURES / "inventory-a.yaml")
        for target_id in ("unknown", "evaluation_current", "generation_stale", "generation_down", "generation_wrong_receipt"):
            spec = self.spec.to_dict()
            spec["targets"] = dict(spec["targets"])
            spec["targets"]["generation"] = target_id
            with self.subTest(target_id=target_id), self.assertRaises(SchemaError):
                registry.preflight(type(self.spec).from_dict(spec))

    def test_preflight_rejects_protocol_version_mismatch(self):
        registry = TargetRegistry.from_inventory(FIXTURES / "inventory-a.yaml")
        target = registry.resolve("generation_current")
        object.__setattr__(target, "_health", HealthReport(True, "https", "v2"))
        with self.assertRaises(SchemaError):
            registry.preflight(self.spec)

    def test_rejects_raw_secret_and_unsatisfied_capability_requirements(self):
        with tempfile.TemporaryDirectory() as directory:
            unsafe = Path(directory) / "inventory.yaml"
            unsafe.write_text("targets: []\napi_token: do-not-store-this\n")
            with self.assertRaises(SchemaError):
                TargetRegistry.from_inventory(unsafe)
        registry = TargetRegistry.from_inventory(FIXTURES / "inventory-a.yaml")
        spec = self.spec.to_dict()
        spec["targets"] = dict(spec["targets"])
        spec["targets"]["generation"] = "generation_incapable"
        with self.assertRaises(SchemaError):
            registry.preflight(type(self.spec).from_dict(spec))

    def test_registry_rejects_malformed_runtime_target_without_attribute_error(self):
        with self.assertRaises(SchemaError):
            TargetRegistry((object(),))

    def test_preflight_normalizes_unexpected_target_health_and_endpoint_errors(self):
        class ExplodingTarget:
            target_id = "exploding"
            target_kind = "generation"
            options = {}
            bundle = DeploymentBundle("sha256:" + "1" * 64)
            _endpoint_reads = 0

            @property
            def endpoint(self):
                self._endpoint_reads += 1
                if self._endpoint_reads > 1:
                    raise ValueError("endpoint failure")
                return "https://target.example/generate"

            def capabilities(self):
                return CapabilityManifest("linux", frozenset({"asan", "verified_no_network"}), "v1")

            def health(self):
                raise RuntimeError("health failure")

            def prepare(self, bundle):
                return DeploymentReceipt(bundle.digest)

        registry = TargetRegistry((ExplodingTarget(),))
        spec = self.spec.to_dict()
        spec["targets"] = dict(spec["targets"])
        spec["targets"]["generation"] = "exploding"
        with self.assertRaises(SchemaError):
            registry.preflight(type(self.spec).from_dict(spec))

    def test_preflight_rejects_runtime_target_identity_and_endpoint_failures(self):
        class RuntimeTarget:
            target_kind = "generation"
            options = {}
            bundle = DeploymentBundle("sha256:" + "3" * 64)

            def __init__(self, endpoint, explode_id=False, target_id="runtime-target"):
                self._endpoint = endpoint
                self._explode_id = explode_id
                self._target_id = target_id
                self._id_reads = 0

            @property
            def target_id(self):
                self._id_reads += 1
                if self._explode_id and self._id_reads > 1:
                    raise RuntimeError("identity failure")
                return self._target_id

            @property
            def endpoint(self):
                return self._endpoint

            def capabilities(self):
                return CapabilityManifest("linux", frozenset({"asan", "verified_no_network"}), "v1")

            def health(self):
                return HealthReport(True, "https", "v1")

            def prepare(self, bundle):
                return DeploymentReceipt(bundle.digest)

        spec = self.spec.to_dict()
        spec["targets"] = dict(spec["targets"])
        spec["targets"]["generation"] = "runtime-target"
        for target in (RuntimeTarget("file:///tmp/target"), RuntimeTarget("ftp://target.example"), RuntimeTarget("bare-target"), RuntimeTarget("https://token@target.example"), RuntimeTarget("https://target.example?api_key=x"), RuntimeTarget("https://target.example#secret"), RuntimeTarget("https://target.example:0"), RuntimeTarget("https://target.example:bad"), RuntimeTarget("https://target.example:99999")):
            with self.subTest(endpoint=target.endpoint):
                evaluation = RuntimeTarget("https://target.example", target_id="evaluation_current")
                evaluation.target_kind = "evaluation"
                registry = TargetRegistry((target, evaluation))
                with self.assertRaises(SchemaError):
                    registry.preflight(type(self.spec).from_dict(spec))

        evaluation = RuntimeTarget("https://target.example:8443", target_id="evaluation_current")
        evaluation.target_kind = "evaluation"
        registry = TargetRegistry((RuntimeTarget("https://target.example:8443"), evaluation))
        self.assertEqual(registry.preflight(type(self.spec).from_dict(spec)).generation.endpoint, "https://target.example:8443")

        class HealthExplodingTarget:
            target_id = "health-exploding"
            target_kind = "generation"
            endpoint = "https://target.example/generate"
            options = {}
            bundle = DeploymentBundle("sha256:" + "2" * 64)

            def capabilities(self):
                return CapabilityManifest("linux", frozenset({"asan", "verified_no_network"}), "v1")

            def health(self):
                raise RuntimeError("health failure")

            def prepare(self, bundle):
                return DeploymentReceipt(bundle.digest)

        registry = TargetRegistry((HealthExplodingTarget(),))
        spec["targets"]["generation"] = "health-exploding"
        with self.assertRaises(SchemaError):
            registry.preflight(type(self.spec).from_dict(spec))


if __name__ == "__main__":
    unittest.main()
