"""Tests for benchmark task schema validation."""
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from task_schema import TaskValidationError, validate_task, validate_tasks
from utils import load_tasks


def valid_task() -> dict:
    return {
        "id": "task-1",
        "category": "basics",
        "language": "c",
        "title": "Return one",
        "description": "Return the value one.",
        "signature": "int answer(void)",
        "result_format": "%d",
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

    def test_ids_must_be_safe_single_path_components(self):
        for task_id in ("../outside", "/tmp/result", "a/b", ".", ".."):
            task = valid_task()
            task["id"] = task_id
            with self.subTest(task_id=task_id):
                with self.assertRaisesRegex(TaskValidationError, "id"):
                    validate_task(task)

        for task_id in ("c001_max_of", "task-1"):
            task = valid_task()
            task["id"] = task_id
            with self.subTest(task_id=task_id):
                validate_task(task)

    def test_collection_passes_strict_contract_requirement_to_tasks(self):
        task = valid_task()
        del task["contract"]
        with self.assertRaisesRegex(TaskValidationError, "contract"):
            validate_tasks([task], require_contract=True)

    def test_validate_tasks_requires_a_list(self):
        with self.assertRaisesRegex(TaskValidationError, "list"):
            validate_tasks((valid_task(),))

    def test_per_case_setup_must_be_a_string_when_present(self):
        task = valid_task()
        task["tests"][0]["setup"] = 3
        with self.assertRaisesRegex(TaskValidationError, r"tests\[0\]\.setup"):
            validate_task(task)

    def test_expected_must_be_a_json_scalar(self):
        for expected in (None, [], {}):
            task = valid_task()
            task["tests"][0]["expected"] = expected
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(TaskValidationError, "expected"):
                    validate_task(task)

    def test_loader_accepts_legacy_tasks_and_blank_lines(self):
        task = valid_task()
        del task["contract"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.jsonl"
            path.write_text("\n" + __import__("json").dumps(task) + "\n\n")
            self.assertEqual(load_tasks(path), [task])

    def test_strict_loader_error_includes_location_task_and_contract(self):
        task = valid_task()
        del task["contract"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.jsonl"
            path.write_text("\n\n" + __import__("json").dumps(task) + "\n")
            with self.assertRaisesRegex(
                TaskValidationError, rf"{path}:3.*task-1.*contract"
            ):
                load_tasks(path, require_contract=True)

    def test_loader_malformed_json_includes_path_and_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.jsonl"
            path.write_text("\n{bad json}\n")
            with self.assertRaisesRegex(ValueError, rf"{path}.*line 2") as raised:
                load_tasks(path)
        self.assertIsNotNone(raised.exception.__cause__)

    def test_loader_schema_error_includes_path_line_and_task_id(self):
        task = valid_task()
        task["tests"] = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.jsonl"
            path.write_text("\n" + __import__("json").dumps(task) + "\n")
            with self.assertRaisesRegex(
                TaskValidationError, rf"{path}:2.*task-1.*tests"
            ):
                load_tasks(path)


if __name__ == "__main__":
    unittest.main()
