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
from experiment_kernel.targets import TargetRegistry  # noqa: E402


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

    def test_rejects_unknown_role_mismatch_and_unhealthy_or_stale_targets(self):
        registry = TargetRegistry.from_inventory(FIXTURES / "inventory-a.yaml")
        for target_id in ("unknown", "evaluation_current", "generation_stale", "generation_down", "generation_wrong_receipt"):
            spec = self.spec.to_dict()
            spec["targets"] = dict(spec["targets"])
            spec["targets"]["generation"] = target_id
            with self.subTest(target_id=target_id), self.assertRaises(SchemaError):
                registry.preflight(type(self.spec).from_dict(spec))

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


if __name__ == "__main__":
    unittest.main()
