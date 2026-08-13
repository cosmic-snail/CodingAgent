"""Acceptance checks for the immutable Phase-0 General-C baseline.

This module only reads the frozen baseline evidence.  It must never invoke the
legacy compiler, harness, generated binaries, evaluator, or a remote service.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from domain_profiles.general_c import GeneralCProfile  # noqa: E402
from experiment_kernel import ExecutionEvidence, StageResult, StageStatus  # noqa: E402


# Copied from the frozen baseline evidence.  Keeping these values in the test
# makes the compatibility assertion independent of any future evaluator run.
FROZEN_CODE_DIGESTS = {
    "c001_max_of": "4f494aeacfe2d09ec3803a81c7ee1699079efb397503eca4a3531e9e972e3ee9",
    "c002_array_sum": "d4147dbc2400e2c33a7758fda3410a5d8010c663e61f6e62845044628dab00d6",
    "c003_is_even": "3009cea38b3327f3c3f0298284435c5e10b0c5b50a7ba85bf8009c0fee6f502e",
    "c004_clamp": "54d8798fbea5b5cba6e513384211e85326486e790349ec2a952a00a916a47fed",
    "c005_count_positive": "c0a23ed0fa6302da7166c1457e4e37f03c522531b9c42c2295e0615c5da661d4",
    "c006_counter_tick": "6c05afc89d64367b86b850be92991c7f30fc63d44cf03c89390d0e801e1266e9",
    "c007_factorial": "5c318c948feada7dfaf15e9898d550ba8937d31f45e4d9ad528d3c6a15250555",
    "c008_all_true": "8b4bc3fd6fd2defc8e3c7b53c3d2a3e100e708798ff07aeb39b4f5c9406d23d9",
    "c009_fsm_toggle": "1a358505222f7bd9f17618ea95bd449e210c5308905bacae9895b5409d116c0d",
    "c010_io_map": "455c1c618624d9c01e5d5f5e808acf23e724bd5d6e6af5ec81604a5e83b805d6",
    "c011_fib": "5a67101e75d8e71061a882d3140ea2696bcfc2793b392f700212bd0eacd12eac",
    "c012_is_prime": "7879e4137467913d420fd0582c567236fde5427faa0e066c59dd5264a6a81462",
}


def baseline_root() -> Path:
    """Locate ignored frozen evidence without treating it as a test output."""
    override = os.environ.get("GENERAL_C_BASELINE_ROOT")
    if override:
        return Path(override)
    if (REPO / "generated").is_dir():
        return REPO
    # Worktrees intentionally exclude ignored baseline artifacts; their shared
    # checkout is the read-only evidence source for this acceptance test.
    if REPO.parent.name == ".worktrees":
        return REPO.parent.parent
    return REPO


def digest_manifest(root: Path) -> dict[str, str]:
    return {
        source.parent.name: hashlib.sha256(source.read_bytes()).hexdigest()
        for source in sorted((root / "generated").glob("*/code.c"))
    }


def evidence(candidate: str, stages: tuple[StageResult, ...]) -> ExecutionEvidence:
    return ExecutionEvidence(1, "sha256:" + candidate * 64, stages)


class GeneralCCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = baseline_root()
        cls.before_manifest = digest_manifest(cls.baseline)

    def tearDown(self):
        self.assertEqual(digest_manifest(self.baseline), self.before_manifest)

    def test_frozen_task_and_result_evidence_have_documented_counts(self):
        tasks = [json.loads(line) for line in (REPO / "data/general_c/tasks.jsonl").read_text().splitlines()]
        with (self.baseline / "results/results.csv").open(newline="") as handle:
            result_rows = list(csv.DictReader(handle))
        summary = json.loads((self.baseline / "results/summary.json").read_text())

        self.assertEqual(len(tasks), 12)
        self.assertEqual(sum(len(task["tests"]) for task in tasks), 73)
        self.assertEqual(len(result_rows), 12)
        self.assertEqual({row["id"] for row in result_rows}, {task["id"] for task in tasks})
        self.assertEqual(summary["total_tasks"], 12)
        self.assertEqual(summary["test_cases"], {"passed": 73, "total": 73})
        self.assertEqual(
            {name: summary[name] for name in ("Compile@1", "Functional@1", "TestPassRate")},
            {"Compile@1": 1.0, "Functional@1": 1.0, "TestPassRate": 1.0},
        )

    def test_profile_exposes_each_frozen_task_and_baseline_metric_meanings(self):
        profile = GeneralCProfile()
        tasks = [json.loads(line) for line in (REPO / "data/general_c/tasks.jsonl").read_text().splitlines()]
        self.assertEqual(tuple(stage.stage_id for stage in profile.evaluation_stages()), ("compile", "functional"))
        self.assertEqual([profile.validate_task(task).task_id for task in tasks], [task["id"] for task in tasks])

        signals = {item.name: item.value for item in profile.derive_domain_signals(evidence("a", (
            StageResult(1, "compile", StageStatus.PASS),
            StageResult(1, "functional", StageStatus.PASS, payload={"passed_tests": 73, "total_tests": 73}),
        )))}
        self.assertEqual(signals["general_c/Compile@1"], 1.0)
        self.assertEqual(signals["general_c/Functional@1"], 1.0)
        self.assertEqual(signals["general_c/TestPassRate"], 1.0)

    def test_legacy_verdict_mapping_and_non_candidate_errors_are_explicit(self):
        profile = GeneralCProfile()
        compile_error = {item.name: item.value for item in profile.derive_domain_signals(evidence("b", (
            StageResult(1, "compile", StageStatus.FAIL),
            StageResult(1, "functional", StageStatus.SKIPPED, payload={"passed_tests": 0, "total_tests": 4}),
        )))}
        self.assertEqual(compile_error["general_c/Compile@1"], 0.0)

        for verdict in ("runtime_error", "timeout", "wrong_answer", "unexpected_output"):
            with self.subTest(verdict=verdict):
                signals = {item.name: item.value for item in profile.derive_domain_signals(evidence("c", (
                    StageResult(1, "compile", StageStatus.PASS),
                    StageResult(1, "functional", StageStatus.FAIL, verdict, {"passed_tests": 3, "total_tests": 4}),
                )))}
                self.assertEqual((signals["general_c/Compile@1"], signals["general_c/Functional@1"]), (1.0, 0.0))

        passed = {item.name: item.value for item in profile.derive_domain_signals(evidence("d", (
            StageResult(1, "compile", StageStatus.PASS),
            StageResult(1, "functional", StageStatus.PASS, payload={"passed_tests": 4, "total_tests": 4}),
        )))}
        self.assertEqual((passed["general_c/Compile@1"], passed["general_c/Functional@1"]), (1.0, 1.0))

        for status in (StageStatus.ORACLE_ERROR, StageStatus.INFRASTRUCTURE_ERROR):
            with self.subTest(status=status):
                missing_or_corrupt = StageResult(1, "functional", status, "missing/corrupt result")
                self.assertFalse(missing_or_corrupt.is_candidate_failure)

    def test_partial_counts_and_pooled_test_pass_rate_are_not_task_average(self):
        profile = GeneralCProfile()
        policy = {item.name: item for item in profile.metric_policy().metric_specs}
        self.assertEqual(policy["general_c/Compile@1"].aggregation, "task_average")
        self.assertEqual(policy["general_c/Functional@1"].aggregation, "task_average")
        self.assertEqual(policy["general_c/TestPassRate"].aggregation, "pooled_ratio")

        def signals(candidate: str, passed: int, total: int) -> dict[str, float]:
            return {item.name: item.value for item in profile.derive_domain_signals(evidence(candidate, (
                StageResult(1, "compile", StageStatus.PASS),
                StageResult(1, "functional", StageStatus.FAIL, payload={"passed_tests": passed, "total_tests": total}),
            )))}

        first, second = signals("e", 3, 4), signals("f", 1, 2)
        pooled = (first["general_c/passed_tests"] + second["general_c/passed_tests"]) / (
            first["general_c/total_tests"] + second["general_c/total_tests"]
        )
        self.assertEqual(pooled, 4 / 6)
        self.assertNotEqual(pooled, (first["general_c/TestPassRate"] + second["general_c/TestPassRate"]) / 2)

    def test_generated_code_manifest_is_frozen_before_and_after_acceptance(self):
        self.assertEqual(self.before_manifest, FROZEN_CODE_DIGESTS)


if __name__ == "__main__":
    unittest.main()
