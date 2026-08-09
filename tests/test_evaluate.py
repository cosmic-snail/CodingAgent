"""Tests for benchmark functional verdict aggregation."""
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from evaluate import is_functional_pass, summarize_rows


class FunctionalPassTests(unittest.TestCase):
    def test_only_pass_verdict_with_all_cases_passing_is_functional(self):
        self.assertTrue(is_functional_pass("pass", 2, 2))
        self.assertFalse(is_functional_pass("unexpected_output", 2, 2))


class SummaryRowsTests(unittest.TestCase):
    def test_aggregates_compile_functional_and_test_case_metrics(self):
        rows = [
            {"category": "a", "compile": "1", "functional": "1", "passed": 2, "total": 2,
             "error_type": "pass"},
            {"category": "a", "compile": "1", "functional": "0", "passed": 1, "total": 2,
             "error_type": "wrong_answer"},
            {"category": "b", "compile": "0", "functional": "0", "passed": 0, "total": 0,
             "error_type": "compile_error"},
        ]

        summary = summarize_rows(rows)

        self.assertEqual(summary["Compile@1"], 0.6667)
        self.assertEqual(summary["Functional@1"], 0.3333)
        self.assertEqual(summary["TestPassRate"], 0.75)
        self.assertEqual(summary["test_cases"], {"passed": 3, "total": 4})
        self.assertEqual(summary["by_category"]["a"], {
            "n": 2, "Compile@1": 1.0, "Functional@1": 0.5,
        })

    def test_quality_metrics_do_not_change_baseline_metrics(self):
        rows = [{
            "id": "a", "category": "a", "compile": "1", "functional": "1", "passed": 1, "total": 1,
            "error_type": "pass",
        }]

        summary = summarize_rows(rows, {
            "a": {"warning_free": False, "sanitizer_pass": True},
        })

        self.assertEqual(summary["Compile@1"], 1.0)
        self.assertEqual(summary["Functional@1"], 1.0)
        self.assertEqual(summary["TestPassRate"], 1.0)
        self.assertEqual(summary["quality_tasks"], 1)
        self.assertEqual(summary["WarningFree@1"], 0.0)
        self.assertEqual(summary["SanitizerPass@1"], 1.0)

    def test_quality_requires_coverage_for_every_row_id(self):
        rows = [
            {"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
            {"id": "b", "category": "b", "compile": "1", "functional": "1", "error_type": "pass"},
        ]

        with self.assertRaisesRegex(ValueError, "missing.*b"):
            summarize_rows(rows, {"a": {"warning_free": True, "sanitizer_pass": True}})

    def test_quality_rejects_unknown_task_id(self):
        rows = [{"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"}]

        with self.assertRaisesRegex(ValueError, "unknown.*b"):
            summarize_rows(rows, {
                "a": {"warning_free": True, "sanitizer_pass": True},
                "b": {"warning_free": True, "sanitizer_pass": True},
            })

    def test_quality_requires_both_boolean_flags(self):
        rows = [{"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"}]

        with self.assertRaisesRegex(ValueError, "sanitizer_pass"):
            summarize_rows(rows, {"a": {"warning_free": True}})
        with self.assertRaisesRegex(ValueError, "warning_free.*bool"):
            summarize_rows(rows, {"a": {"warning_free": "true", "sanitizer_pass": True}})

    def test_quality_rejects_missing_or_duplicate_row_ids(self):
        with self.assertRaisesRegex(ValueError, "missing id"):
            summarize_rows([{"category": "a", "compile": "1", "functional": "1", "error_type": "pass"}], {})
        duplicate_rows = [
            {"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
            {"id": "a", "category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
        ]
        with self.assertRaisesRegex(ValueError, "duplicate.*a"):
            summarize_rows(duplicate_rows, {"a": {"warning_free": True, "sanitizer_pass": True}})

    def test_defaults_missing_test_case_counts_to_zero(self):
        summary = summarize_rows([
            {"category": "a", "compile": "1", "functional": "1", "error_type": "pass"},
        ])

        self.assertEqual(summary["test_cases"], {"passed": 0, "total": 0})
        self.assertEqual(summary["TestPassRate"], 0)

    def test_empty_rows_allow_empty_quality_data(self):
        summary = summarize_rows([], {})

        self.assertEqual(summary["quality_tasks"], 0)
        self.assertEqual(summary["WarningFree@1"], 0)
        self.assertEqual(summary["SanitizerPass@1"], 0)


if __name__ == "__main__":
    unittest.main()
