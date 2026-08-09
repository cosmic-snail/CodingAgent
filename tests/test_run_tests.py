"""Tests for functional-test output comparison and execution verdicts."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from run_tests import compare_output, run_task


def task() -> dict:
    return {
        "id": "task-1",
        "tests": [
            {"call": "one()", "expected": 1},
            {"call": "two()", "expected": 2},
        ],
    }


class CompareOutputTests(unittest.TestCase):
    def test_exact_output_passes_all_cases(self):
        result = compare_output(task(), "1\n2\n")

        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["passed"], 2)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["tests"], [
            {"case": 0, "call": "one()", "expected": "1", "got": "1", "pass": True},
            {"case": 1, "call": "two()", "expected": "2", "got": "2", "pass": True},
        ])
        self.assertEqual(result["extra_output"], [])

    def test_missing_second_line_is_wrong_answer(self):
        result = compare_output(task(), "1\n")

        self.assertEqual(result["verdict"], "wrong_answer")
        self.assertEqual(result["tests"][1]["got"], "<no output>")

    def test_extra_nonblank_line_is_unexpected_output(self):
        result = compare_output(task(), "1\n2\nDEBUG\n")

        self.assertEqual(result["verdict"], "unexpected_output")
        self.assertEqual(result["extra_output"], ["DEBUG"])


class RunTaskTests(unittest.TestCase):
    def test_timeout_expired_returns_timeout_verdict(self):
        with patch("run_tests.subprocess.run", side_effect=subprocess.TimeoutExpired("test_bin", 5)):
            result = run_task(task(), Path("test_bin"), 5)

        self.assertEqual(result["verdict"], "timeout")

    def test_nonzero_return_code_returns_runtime_error_and_stderr(self):
        completed = subprocess.CompletedProcess(
            args=["test_bin"], returncode=3, stdout="", stderr="boom")
        with patch("run_tests.subprocess.run", return_value=completed):
            result = run_task(task(), Path("test_bin"), 5)

        self.assertEqual(result["verdict"], "runtime_error")
        self.assertEqual(result["stderr"], "boom")


if __name__ == "__main__":
    unittest.main()
