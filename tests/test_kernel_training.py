"""Framework-free training contracts and checkpoint evaluation tests."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.contracts import CheckpointArtifact, NamedSignal, SchemaError, SignalVector
from experiment_kernel.training import (
    AlternateFakeTrainerAdapter, FakeTrainerAdapter, FunctionalGatePolicy,
    TrainingRequest, TrainingResult,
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
        request = build_checkpoint_evaluation(
            CheckpointArtifact(1, "model", "checkpoints/model", "sha256:" + "a" * 64), "held_out"
        )
        self.assertEqual(request["split"], "held_out")
        self.assertEqual(request["checkpoint_lineage"]["checkpoint_digest"], "sha256:" + "a" * 64)
        self.assertNotIn("training_outputs", request)

    def test_adapters_share_public_request_and_result_schema(self):
        request = TrainingRequest(1, "train-plan/v1", (FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 1.0}).score(signals()),))
        first = FakeTrainerAdapter("first")
        second = AlternateFakeTrainerAdapter("second")
        first_result = first.train(request)
        second_result = second.train(request)
        self.assertIsInstance(first_result, TrainingResult)
        self.assertEqual(set(first_result.to_dict()), set(second_result.to_dict()))
        self.assertEqual(TrainingResult.from_dict(first_result.to_dict(), request), first_result)
        self.assertEqual(TrainingResult.from_dict(second_result.to_dict(), request), second_result)

    def test_result_rejects_incompatible_schema_and_request_digest(self):
        request = TrainingRequest(1, "train-plan/v1", ())
        result = FakeTrainerAdapter().train(request)
        invalid = result.to_dict()
        invalid["unexpected"] = True
        with self.assertRaises(SchemaError):
            TrainingResult.from_dict(invalid, request)
        invalid = result.to_dict()
        invalid["request_digest"] = "sha256:" + "b" * 64
        with self.assertRaises(SchemaError):
            TrainingResult.from_dict(invalid, request)
        with self.assertRaises((AttributeError, TypeError)):
            result.metrics["mutate"] = 1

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

    def test_submit_training_rejects_adapter_result_for_another_request(self):
        request = TrainingRequest(1, "train-plan/v1", ())
        other = TrainingRequest(1, "other-plan/v1", ())
        class Spec:
            training_plan = "train-plan/v1"
            class targets:
                training = "trainer"
        class Registry:
            def resolve(self, target_id):
                return object()
        class BadAdapter:
            adapter_id = "bad"
            adapter_version = "bad/v1"
            def train(self, ignored):
                return FakeTrainerAdapter("fake").train(other)
        with self.assertRaises(SchemaError):
            submit_training(Spec(), Registry(), BadAdapter(), request)

    def test_submit_training_rejects_plan_mismatch_before_resolution_or_adapter(self):
        request = TrainingRequest(1, "other-plan/v1", ())
        class Spec:
            training_plan = "train-plan/v1"
            class targets:
                training = "trainer"
        class Registry:
            def resolve(self, target_id):
                raise AssertionError("mismatched plan must not resolve target")
        adapter = FakeTrainerAdapter()
        with self.assertRaises(SchemaError):
            submit_training(Spec(), Registry(), adapter, request)
        self.assertEqual(adapter.requests, [])

    def test_submit_training_rejects_adapter_attribution_mismatch(self):
        request = TrainingRequest(1, "train-plan/v1", ())
        class Spec:
            training_plan = "train-plan/v1"
            class targets:
                training = "trainer"
        class Registry:
            def resolve(self, target_id):
                return object()
        class BadAdapter:
            adapter_id = "expected"
            adapter_version = "expected/v1"
            def train(self, request):
                return FakeTrainerAdapter("actual").train(request)
        with self.assertRaises(SchemaError):
            submit_training(Spec(), Registry(), BadAdapter(), request)

    def test_public_training_records_round_trip_and_reject_unknown_or_bad_digest(self):
        policy = FunctionalGatePolicy(1, "safe_c/v1", "safe_c/functional", {"safe_c/asan": 1.0})
        reward = policy.score(signals())
        request = TrainingRequest(1, "train-plan/v1", (reward,))
        self.assertEqual(FunctionalGatePolicy.from_dict(policy.to_dict()), policy)
        self.assertEqual(type(reward).from_dict(reward.to_dict()), reward)
        self.assertEqual(TrainingRequest.from_dict(request.to_dict()), request)
        for value, parser in ((policy.to_dict(), FunctionalGatePolicy.from_dict),
                              (reward.to_dict(), type(reward).from_dict),
                              (request.to_dict(), TrainingRequest.from_dict)):
            invalid = dict(value)
            invalid["unexpected"] = True
            with self.subTest(parser=parser), self.assertRaises(SchemaError):
                parser(invalid)
        invalid = request.to_dict()
        invalid["request_digest"] = "sha256:" + "b" * 64
        with self.assertRaises(SchemaError):
            TrainingRequest.from_dict(invalid)
        invalid = policy.to_dict()
        invalid["digest"] = "sha256:" + "b" * 64
        with self.assertRaises(SchemaError):
            FunctionalGatePolicy.from_dict(invalid)
        invalid = reward.to_dict()
        invalid["input_signal_value"] = {"schema_version": 1, "signals": []}
        with self.assertRaises(SchemaError):
            type(reward).from_dict(invalid)

    def test_checkpoint_evaluation_requires_checkpoint_artifact(self):
        class FakeCheckpoint:
            digest = "sha256:" + "a" * 64
        with self.assertRaises(SchemaError):
            build_checkpoint_evaluation(FakeCheckpoint(), "held_out")
        checkpoint = CheckpointArtifact(1, "model", "checkpoints/model", "sha256:" + "a" * 64)
        self.assertEqual(build_checkpoint_evaluation(checkpoint, "held_out")["checkpoint_lineage"]["checkpoint_digest"], checkpoint.digest)


if __name__ == "__main__":
    unittest.main()
