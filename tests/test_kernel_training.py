"""Framework-free training contracts and checkpoint evaluation tests."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.contracts import NamedSignal, SchemaError, SignalVector
from experiment_kernel.training import (
    FakeTrainerAdapter, FunctionalGatePolicy, TrainingRequest,
    build_checkpoint_evaluation, submit_training,
)


def signals(functional=True, asan=1.0):
    return SignalVector(1, (
        NamedSignal(1, "safe_c/functional", functional),
        NamedSignal(1, "safe_c/asan", asan),
    ))


class KernelTrainingTests(unittest.TestCase):
    def test_reward_record_does_not_mutate_evidence_or_signals(self):
        vector = signals()
        policy = FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 2.0})
        before = vector.to_dict()
        record = policy.score(vector)
        self.assertEqual(vector.to_dict(), before)
        self.assertEqual(record.score, 2.0)
        self.assertEqual(record.policy_digest, policy.digest)
        self.assertEqual(record.to_dict()["input_signal_value"], before)
        self.assertEqual(record.input_signal_identity, __import__("experiment_kernel").canonical_digest(before))
        with self.assertRaises((AttributeError, TypeError)):
            vector.signals[0].value["mutate"] = True

    def test_policy_digest_is_stable_and_versioned(self):
        first = FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 2.0})
        second = FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 2.0})
        changed = FunctionalGatePolicy(1, "safe_c/v2", "safe_c/functional", {"safe_c/asan": 2.0})
        self.assertEqual(first.digest, second.digest)
        self.assertNotEqual(first.digest, changed.digest)
        self.assertEqual(first.version, "safe_c/v1")

    def test_functional_gate_returns_zero_when_functional_signal_is_false(self):
        policy = FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 5.0})
        record = policy.score(signals(functional=False, asan=1.0))
        self.assertFalse(record.gated_in)
        self.assertEqual(record.score, 0.0)

    def test_checkpoint_evaluation_rejects_train_and_development(self):
        for split in ("train", "development"):
            with self.subTest(split=split), self.assertRaises(SchemaError):
                build_checkpoint_evaluation("sha256:" + "a" * 64, split)
        request = build_checkpoint_evaluation("sha256:" + "a" * 64, "held_out")
        self.assertEqual(request["split"], "held_out")
        self.assertEqual(request["checkpoint_lineage"]["checkpoint_digest"], "sha256:" + "a" * 64)
        self.assertNotIn("training_outputs", request)

    def test_adapters_share_public_request_and_result_schema(self):
        request = TrainingRequest(1, "train-plan/v1", (FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 1.0}).score(signals()),))
        first = FakeTrainerAdapter("first")
        second = FakeTrainerAdapter("second")
        self.assertEqual(set(first.train(request)), set(second.train(request)))
        self.assertEqual(set(first.train(request)), {"schema_version", "request_digest", "adapter_id", "accepted"})

    def test_disabled_training_never_resolves_or_invokes_target(self):
        class Spec:
            training_plan = None
            class targets:
                training = None
        spec = Spec()
        class Registry:
            def resolve(self, target_id):
                raise AssertionError("disabled training must not resolve a target")
        adapter = FakeTrainerAdapter("fake")
        request = TrainingRequest(1, "train-plan/v1", ())
        self.assertIsNone(submit_training(spec, Registry(), adapter, request))
        self.assertEqual(adapter.requests, [])


if __name__ == "__main__":
    unittest.main()
