"""Acceptance checks for the immutable Phase-0 General-C baseline.

This module only reads the frozen baseline evidence.  It must never invoke the
legacy compiler, harness, generated binaries, evaluator, or a remote service.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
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

EVIDENCE_FIXTURE = REPO / "tests/fixtures/general_c_baseline_v0_1.json"
PINNED_EVIDENCE_COMMIT = "d8006fb5adc570089864b8f97519d529259b086f"


def load_frozen_evidence() -> dict:
    root = Path("/Users/simon/CodingAgent")
    fixture = json.loads(subprocess.run(
        ["git", "-C", str(root), "show", f"{PINNED_EVIDENCE_COMMIT}:{EVIDENCE_FIXTURE.relative_to(REPO)}"],
        check=True, capture_output=True, text=True,
    ).stdout)
    if set(fixture) != {"canonical_root", "code_c", "result_files"}:
        raise ValueError("frozen evidence fixture has an invalid schema")
    return fixture


def _regular_file(root: Path, relative: str) -> Path:
    path = root / relative
    current = root
    for component in Path(relative).parts:
        current = current / component
        if current.is_symlink():
            raise ValueError(f"evidence source has a symlink component: {relative}")
    if not path.is_file() or path.resolve().parent != (root / Path(relative).parent).resolve():
        raise ValueError(f"evidence source is not a regular contained file: {relative}")
    return path


def _sha256(path: Path) -> str:
    root = Path("/Users/simon/CodingAgent")
    return hashlib.sha256(read_evidence_bytes(root, str(path.relative_to(root)))).hexdigest()


def read_evidence_bytes(root: Path, relative: str) -> bytes:
    """Fail closed unless POSIX descriptor-relative no-follow traversal exists."""
    if not isinstance(getattr(os, "O_DIRECTORY", None), int) or not isinstance(getattr(os, "O_NOFOLLOW", None), int) or os.open not in os.supports_dir_fd:
        raise ValueError("evidence reader requires POSIX descriptor-relative support")
    parts = Path(relative).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("unsafe evidence path")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        try:
            if not stat.S_ISREG(os.fstat(file_fd).st_mode):
                raise ValueError("evidence target is not a regular file")
            chunks = []
            while chunk := os.read(file_fd, 1024 * 1024):
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            os.close(file_fd)
    finally:
        os.close(fd)


def validate_baseline_root(root: Path, fixture: dict) -> Path:
    """Accept only the configured historical checkout and exact artifact bytes."""
    expected_root = Path(fixture["canonical_root"])
    try:
        resolved_root = root.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ValueError("baseline root is not the configured canonical checkout") from exc
    if root.absolute() != resolved_root or resolved_root != expected_root.resolve(strict=True):
        raise ValueError("baseline root is not the configured canonical checkout")
    if not (resolved_root / ".git").exists():
        raise ValueError("baseline root is not a git checkout")
    top_level = subprocess.run(
        ["git", "-C", str(resolved_root), "rev-parse", "--show-toplevel"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    commit = subprocess.run(
        ["git", "-C", str(resolved_root), "rev-parse", f"{PINNED_EVIDENCE_COMMIT}^{{commit}}"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    if Path(top_level).resolve() != resolved_root or commit != PINNED_EVIDENCE_COMMIT:
        raise ValueError("baseline checkout has an unexpected git identity")
    expected_files = {
        **{f"generated/{task_id}/code.c": digest for task_id, digest in fixture["code_c"].items()},
        **fixture["result_files"],
    }
    for relative, expected_digest in expected_files.items():
        path = _regular_file(resolved_root, relative)
        if _sha256(path) != expected_digest:
            raise ValueError(f"baseline evidence digest mismatch: {relative}")
    return resolved_root


def resolve_baseline_root(environment: dict[str, str] | None = None) -> Path:
    fixture = load_frozen_evidence()
    environment = os.environ if environment is None else environment
    configured = environment.get("GENERAL_C_BASELINE_ROOT", fixture["canonical_root"])
    return validate_baseline_root(Path(configured), fixture)


def evidence_snapshot(root: Path) -> dict[str, tuple[int, int, int, str]]:
    fixture = load_frozen_evidence()
    paths = [*(f"generated/{task_id}/code.c" for task_id in fixture["code_c"]), *fixture["result_files"]]
    return {
        relative: (path.stat().st_dev, path.stat().st_ino, path.stat().st_size, _sha256(path))
        for relative in paths
        for path in (_regular_file(root, relative),)
    }


def digest_manifest(root: Path) -> dict[str, str]:
    return {
        task_id: hashlib.sha256(read_evidence_bytes(root, f"generated/{task_id}/code.c")).hexdigest()
        for task_id in load_frozen_evidence()["code_c"]
    }


def evidence(candidate: str, stages: tuple[StageResult, ...]) -> ExecutionEvidence:
    return ExecutionEvidence(1, "sha256:" + candidate * 64, stages)


def parse_frozen_results(summary_bytes: bytes, csv_bytes: bytes) -> tuple[dict, list[dict[str, str]]]:
    summary = json.loads(summary_bytes)
    rows = list(csv.DictReader(csv_bytes.decode().splitlines()))
    required = {"total_tasks", "test_cases", "Compile@1", "Functional@1", "TestPassRate"}
    columns = {"id", "compile", "functional", "test_pass_rate", "error_type"}
    if (not isinstance(summary, dict) or set(summary) < required or not rows or
            any(not columns <= set(row) for row in rows) or len({row["id"] for row in rows}) != len(rows)):
        raise ValueError("malformed frozen result evidence")
    try:
        compile_total = sum(int(row["compile"]) for row in rows)
        functional_total = sum(int(row["functional"]) for row in rows)
        rates = [float(row["test_pass_rate"]) for row in rows]
    except (TypeError, ValueError) as exc:
        raise ValueError("malformed frozen result evidence") from exc
    if any(row["compile"] not in {"0", "1"} or row["functional"] not in {"0", "1"} or not 0 <= rate <= 1 for row, rate in zip(rows, rates)):
        raise ValueError("malformed frozen result evidence")
    cases = summary["test_cases"]
    if (not isinstance(cases, dict) or not isinstance(cases.get("passed"), int) or not isinstance(cases.get("total"), int) or
            cases["total"] < 1 or not 0 <= cases["passed"] <= cases["total"]):
        raise ValueError("malformed frozen result evidence")
    for row in rows:
        verdict = row["error_type"]
        allowed = {"pass", "compile_error", "runtime_error", "timeout", "wrong_answer", "unexpected_output", "no_generation", "oracle_error", "infrastructure_error"}
        if verdict not in allowed:
            raise ValueError("contradictory frozen result evidence")
        if verdict == "pass" and not (row["compile"] == row["functional"] == "1"):
            raise ValueError("contradictory frozen result evidence")
        if verdict == "compile_error" and not (row["compile"] == row["functional"] == "0"):
            raise ValueError("contradictory frozen result evidence")
        if verdict in {"runtime_error", "timeout", "wrong_answer", "unexpected_output"} and not (row["compile"] == "1" and row["functional"] == "0"):
            raise ValueError("contradictory frozen result evidence")
        if verdict in {"no_generation", "oracle_error", "infrastructure_error"} and (row["compile"] == "1" or row["functional"] == "1"):
            raise ValueError("contradictory frozen result evidence")
    if (summary["total_tasks"] != len(rows) or summary["Compile@1"] != compile_total / len(rows) or
            summary["Functional@1"] != functional_total / len(rows) or summary["TestPassRate"] != cases["passed"] / cases["total"]):
        raise ValueError("contradictory frozen result evidence")
    return summary, rows


class GeneralCCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = resolve_baseline_root()
        cls.before_manifest = digest_manifest(cls.baseline)
        cls.before_evidence = evidence_snapshot(cls.baseline)

    def tearDown(self):
        self.assertEqual(digest_manifest(self.baseline), self.before_manifest)
        self.assertEqual(evidence_snapshot(self.baseline), self.before_evidence)

    def test_frozen_task_and_result_evidence_have_documented_counts(self):
        tasks = [json.loads(line) for line in (REPO / "data/general_c/tasks.jsonl").read_text().splitlines()]
        summary, result_rows = parse_frozen_results(
            read_evidence_bytes(self.baseline, "results/summary.json"),
            read_evidence_bytes(self.baseline, "results/results.csv"),
        )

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
        self.assertTrue(all(row["error_type"] == "pass" and row["compile"] == row["functional"] == "1" and row["test_pass_rate"] == "1.00" for row in result_rows))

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

    def test_baseline_root_rejects_an_arbitrary_override(self):
        with self.assertRaisesRegex(ValueError, "canonical"):
            resolve_baseline_root({"GENERAL_C_BASELINE_ROOT": "/tmp/forged"})

    def test_baseline_root_rejects_mismatched_result_digest(self):
        fixture = load_frozen_evidence()
        forged = {**fixture, "result_files": {**fixture["result_files"], "results/summary.json": "0" * 64}}
        with self.assertRaisesRegex(ValueError, "digest"):
            validate_baseline_root(Path(fixture["canonical_root"]), forged)

    def test_intermediate_task_directory_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "generated").mkdir()
            (root / "target").mkdir()
            (root / "generated/task").symlink_to(root / "target", target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symlink component"):
                _regular_file(root, "generated/task/code.c")

    def test_malformed_hash_verified_result_payload_is_rejected_by_parser(self):
        with self.assertRaisesRegex(ValueError, "malformed"):
            parse_frozen_results(b'{"total_tasks": 12}', b"id\n")

    def test_contradictory_csv_is_rejected_by_parser(self):
        with self.assertRaisesRegex(ValueError, "contradictory"):
            parse_frozen_results(
                b'{"total_tasks":1,"test_cases":{"passed":1,"total":1},"Compile@1":1.0,"Functional@1":1.0,"TestPassRate":1.0}',
                b"id,compile,functional,test_pass_rate,error_type\ntask,1,0,1.00,pass\n",
            )

    def test_pooled_rate_and_legacy_mapping_are_enforced(self):
        with self.assertRaisesRegex(ValueError, "contradictory"):
            parse_frozen_results(
                b'{"total_tasks":2,"test_cases":{"passed":4,"total":6},"Compile@1":1.0,"Functional@1":0.5,"TestPassRate":0.5}',
                b"id,compile,functional,test_pass_rate,error_type\na,1,1,0.75,pass\nb,1,0,0.50,wrong_answer\n",
            )

    def test_impossible_compile_error_and_unknown_verdict_are_rejected(self):
        summary = b'{"total_tasks":1,"test_cases":{"passed":0,"total":1},"Compile@1":0.0,"Functional@1":0.0,"TestPassRate":0.0}'
        for verdict, compile_value, functional_value in (("compile_error", "0", "1"), ("made_up", "0", "0")):
            with self.subTest(verdict=verdict), self.assertRaisesRegex(ValueError, "contradictory"):
                parse_frozen_results(summary, f"id,compile,functional,test_pass_rate,error_type\ntask,{compile_value},{functional_value},0.00,{verdict}\n".encode())


if __name__ == "__main__":
    unittest.main()
