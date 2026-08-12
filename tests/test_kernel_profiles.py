"""Tests for pluggable experiment-domain profiles."""
import copy
import sys
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from domain_profiles.general_c import GeneralCProfile  # noqa: E402
from experiment_kernel import (  # noqa: E402
    ExecutionEvidence,
    MetricSpec,
    MetricPolicy,
    NamedSignal,
    OracleSpec,
    SchemaError,
    StageResult,
    StageSpec,
    StageStatus,
    TaskSpec,
)
from experiment_kernel.profiles import DomainProfile, ProfileRegistry  # noqa: E402


def legacy_task():
    return {
        "id": "task-1", "category": "basics", "language": "c",
        "title": "Return one", "description": "Return one.",
        "signature": "int answer(void)", "result_format": "%d",
        "tests": [{"call": "answer()", "expected": 1}],
    }


class KernelProfileTests(unittest.TestCase):
    def test_general_c_converts_a_valid_legacy_task_without_mutation(self):
        raw = legacy_task()
        original = copy.deepcopy(raw)

        task = GeneralCProfile().validate_task(raw)

        self.assertEqual(raw, original)
        self.assertEqual(task.task_id, "task-1")
        self.assertEqual(task.specification["domain_profile"], "general_c/v1")
        self.assertEqual(task.specification["domain_payload"]["schema_version"], 1)
        self.assertEqual(task.specification["domain_payload"]["legacy_task"]["tests"][0]["call"], "answer()")

    def test_general_c_declares_compile_and_functional_stages(self):
        self.assertEqual(
            tuple(stage.stage_id for stage in GeneralCProfile().evaluation_stages()),
            ("compile", "functional"),
        )

    def test_general_c_derives_baseline_namespaced_signals(self):
        evidence = ExecutionEvidence(
            1, "sha256:" + "a" * 64,
            (
                StageResult(1, "compile", StageStatus.PASS),
                StageResult(1, "functional", StageStatus.FAIL, payload={"passed_tests": 3, "total_tests": 4}),
            ),
        )
        signals = {signal.name: signal.value for signal in GeneralCProfile().derive_domain_signals(evidence)}
        self.assertEqual(signals, {
            "general_c/Compile@1": 1.0,
            "general_c/Functional@1": 0.0,
            "general_c/TestPassRate": 0.75,
            "general_c/passed_tests": 3,
            "general_c/total_tests": 4,
        })

    def test_general_c_metric_policy_explicitly_pools_unequal_test_counts(self):
        profile = GeneralCProfile()
        policy = {spec.name: spec for spec in profile.metric_policy().metric_specs}
        self.assertEqual(policy["general_c/Compile@1"].aggregation, "task_average")
        self.assertEqual(policy["general_c/Functional@1"].aggregation, "task_average")
        ratio = policy["general_c/TestPassRate"]
        self.assertEqual(ratio.aggregation, "pooled_ratio")
        self.assertEqual(ratio.numerator_signal, "general_c/passed_tests")
        self.assertEqual(ratio.denominator_signal, "general_c/total_tests")

        def signals(passed, total):
            evidence = ExecutionEvidence(1, "sha256:" + ("a" if total == 4 else "b") * 64, (
                StageResult(1, "functional", StageStatus.FAIL, payload={"passed_tests": passed, "total_tests": total}),
            ))
            return {signal.name: signal.value for signal in profile.derive_domain_signals(evidence)}

        first, second = signals(3, 4), signals(1, 2)
        pooled = (first[ratio.numerator_signal] + second[ratio.numerator_signal]) / (
            first[ratio.denominator_signal] + second[ratio.denominator_signal]
        )
        self.assertEqual(pooled, 4 / 6)
        self.assertNotEqual(pooled, (first["general_c/TestPassRate"] + second["general_c/TestPassRate"]) / 2)

    def test_general_c_rejects_functional_evidence_without_valid_test_counts(self):
        profile = GeneralCProfile()
        candidate_id = "sha256:" + "a" * 64
        for payload in ({}, {"passed_tests": 4, "total_tests": 3}, {"passed_tests": True, "total_tests": 1}):
            with self.subTest(payload=payload), self.assertRaises(SchemaError):
                profile.derive_domain_signals(ExecutionEvidence(
                    1, candidate_id,
                    (StageResult(1, "functional", StageStatus.FAIL, payload=payload),),
                ))

    def test_registry_rejects_duplicate_and_unknown_profiles(self):
        registry = ProfileRegistry()
        registry.register(GeneralCProfile())
        with self.assertRaises(SchemaError):
            registry.register(GeneralCProfile())
        with self.assertRaises(SchemaError):
            registry.resolve("unknown")
        for profile_id in ("general_c/foo", "general_c/v0", "general_c/v01"):
            invalid = GeneralCProfile()
            invalid.profile_id = profile_id
            with self.subTest(profile_id=profile_id), self.assertRaises(SchemaError):
                registry.register(invalid)

    def test_external_industrial_control_profile_uses_public_registry_seam(self):
        class IndustrialControlProfile:
            profile_id = "industrial_control_c/v1"

            def validate_task(self, raw):
                return TaskSpec(1, raw["id"], {"domain_payload": dict(raw)})

            def build_oracles(self, task):
                return (OracleSpec(1, "stateful"),)

            def evaluation_stages(self):
                return (StageSpec(1, "stateful"),)

            def derive_domain_signals(self, evidence):
                return (NamedSignal(1, "industrial_control_c/stateful_correct", True),)

            def metric_policy(self):
                return MetricPolicy(1, (MetricSpec(1, "industrial_control_c/stateful_correct", "task_average"),))

        self.assertIsInstance(IndustrialControlProfile(), DomainProfile)
        registry = ProfileRegistry()
        registry.register(IndustrialControlProfile())
        signals = registry.resolve("industrial_control_c/v1").derive_domain_signals(
            ExecutionEvidence(1, "sha256:" + "b" * 64, ())
        )
        self.assertEqual(signals[0].name, "industrial_control_c/stateful_correct")


if __name__ == "__main__":
    unittest.main()
