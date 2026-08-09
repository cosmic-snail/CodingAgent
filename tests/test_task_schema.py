"""Tests for benchmark task schema validation."""
import sys
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from task_schema import TaskValidationError, validate_task, validate_tasks


def valid_task() -> dict:
    return {
        "id": "task-1",
        "category": "basics",
        "language": "c",
        "title": "Return one",
        "description": "Return the value one.",
        "signature": "int answer(void)",
        "result_format": "integer",
        "tests": [{"call": "answer()", "expected": 1}],
        "contract": {
            "valid_inputs": "No inputs.",
            "memory": "Uses no dynamic memory.",
            "overflow": "No arithmetic overflow.",
            "invalid_inputs": "No invalid inputs.",
        },
    }


class TaskSchemaTests(unittest.TestCase):
    def test_complete_contract_is_accepted_in_strict_mode(self):
        validate_task(valid_task(), require_contract=True)

    def test_missing_contract_is_accepted_in_legacy_mode(self):
        task = valid_task()
        del task["contract"]
        validate_task(task)

    def test_missing_contract_is_rejected_in_strict_mode(self):
        task = valid_task()
        del task["contract"]
        with self.assertRaisesRegex(TaskValidationError, "contract"):
            validate_task(task, require_contract=True)

    def test_duplicate_ids_are_rejected(self):
        first = valid_task()
        second = valid_task()
        with self.assertRaisesRegex(TaskValidationError, "duplicate task id"):
            validate_tasks([first, second])

    def test_empty_tests_are_rejected(self):
        task = valid_task()
        task["tests"] = []
        with self.assertRaisesRegex(TaskValidationError, "tests"):
            validate_task(task)

    def test_incomplete_contract_is_rejected(self):
        task = valid_task()
        del task["contract"]["overflow"]
        with self.assertRaisesRegex(TaskValidationError, "overflow"):
            validate_task(task)


if __name__ == "__main__":
    unittest.main()
