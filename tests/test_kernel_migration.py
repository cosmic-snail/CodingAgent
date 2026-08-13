"""Portable identity acceptance tests across deployment inventories."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.canonical import canonical_digest
from experiment_kernel import cli
from experiment_kernel.contracts import Candidate, MetricPolicy, MetricSpec, NamedSignal, SchemaError, TaskSpec
from experiment_kernel.evaluation import build_evaluation_request
from experiment_kernel.spec import load_experiment_spec
from experiment_kernel.targets import TargetRegistry


FIXTURES = REPO / "tests" / "fixtures" / "experiment_kernel"


def portable_projection(inventory):
    spec = load_experiment_spec(FIXTURES / "experiment.yaml")
    task = TaskSpec(1, "task-1", {"description": "return one", "signature": "int f(void);"})
    candidate = Candidate.create("task-1", "v1", "fake", "sha256:" + "a" * 64, {}, 7, b"raw", {"code.c": b"int f(void){return 1;}"})
    request = build_evaluation_request(candidate, {"oracle": "sha256:" + "b" * 64, "limits": "sha256:" + "c" * 64})
    metric = MetricPolicy(1, (MetricSpec(1, "functional", "task_average"),))
    bindings = TargetRegistry.from_inventory(FIXTURES / inventory).preflight(spec)
    return ({"spec": canonical_digest(spec.to_dict()), "task": canonical_digest(task.to_dict()),
             "candidate": canonical_digest(candidate.to_dict()), "logical_request": canonical_digest(request),
             "metric": canonical_digest(metric.to_dict())},
            {role: binding.receipt.bundle_digest for role, binding in
             (("generation", bindings.generation), ("evaluation", bindings.evaluation))},
            {role: binding.capabilities.revision for role, binding in
             (("generation", bindings.generation), ("evaluation", bindings.evaluation))})


class MigrationTests(unittest.TestCase):
    def test_only_inventory_changes_during_target_migration(self):
        identity_a, receipts_a, capabilities_a = portable_projection("inventory-a.yaml")
        identity_b, receipts_b, capabilities_b = portable_projection("inventory-b.yaml")
        self.assertEqual(identity_a, identity_b)
        self.assertNotEqual(receipts_a, receipts_b)
        self.assertNotEqual(capabilities_a, capabilities_b)

    def test_missing_required_capability_prevents_generation_and_evaluation(self):
        source = (FIXTURES / "inventory-b.yaml").read_text().replace(
            "features: [asan, verified_no_network]", "features: [verified_no_network]", 1)
        generation_calls, evaluation_calls, factory_calls = [], [], []

        class SpyRuntime:
            def run(self):
                generation_calls.append("generate")
                evaluation_calls.append("evaluate")
                return "should-not-run"

        with tempfile.TemporaryDirectory() as directory:
            inventory = Path(directory) / "incapable.yaml"
            inventory.write_text(source)
            status = cli.main(["run", "--spec", str(FIXTURES / "experiment.yaml"), "--inventory", str(inventory),
                               "--artifacts", "artifacts", "--ledger", "ledger.sqlite"],
                              runtime_factory=lambda *args: (factory_calls.append("factory") or SpyRuntime()))
        self.assertNotEqual(status, 0)
        self.assertEqual(factory_calls, [])
        self.assertEqual(generation_calls, [])
        self.assertEqual(evaluation_calls, [])


if __name__ == "__main__":
    unittest.main()
