"""Validation helpers for benchmark task definitions."""
from collections.abc import Mapping, Sequence


class TaskValidationError(ValueError):
    """Raised when a benchmark task does not satisfy the task schema."""


GENERAL_FIELDS = (
    "id",
    "category",
    "language",
    "title",
    "description",
    "signature",
    "result_format",
    "tests",
)
CONTRACT_FIELDS = ("valid_inputs", "memory", "overflow", "invalid_inputs")


def _require_text(value, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise TaskValidationError(f"{field} must be a non-empty string")


def _validate_contract(contract) -> None:
    if not isinstance(contract, Mapping):
        raise TaskValidationError("contract must be an object")
    for field in CONTRACT_FIELDS:
        if field not in contract:
            raise TaskValidationError(f"contract.{field} is required")
        _require_text(contract[field], f"contract.{field}")


def validate_task(task, require_contract: bool = False) -> None:
    """Raise TaskValidationError unless *task* satisfies the benchmark schema."""
    if not isinstance(task, Mapping):
        raise TaskValidationError("task must be an object")

    for field in GENERAL_FIELDS:
        if field not in task:
            raise TaskValidationError(f"{field} is required")

    for field in GENERAL_FIELDS:
        if field != "tests":
            _require_text(task[field], field)
    if task["language"] != "c":
        raise TaskValidationError("language must be c")

    tests = task["tests"]
    if not isinstance(tests, list) or not tests:
        raise TaskValidationError("tests must be a non-empty list")
    for index, case in enumerate(tests):
        if not isinstance(case, Mapping):
            raise TaskValidationError(f"tests[{index}] must be an object")
        if "call" not in case:
            raise TaskValidationError(f"tests[{index}].call is required")
        _require_text(case["call"], f"tests[{index}].call")
        if "expected" not in case:
            raise TaskValidationError(f"tests[{index}].expected is required")

    if "contract" in task:
        _validate_contract(task["contract"])
    elif require_contract:
        raise TaskValidationError("contract is required")


def validate_tasks(tasks, require_contract: bool = False) -> None:
    """Validate tasks and reject repeated task identifiers."""
    if not isinstance(tasks, Sequence) or isinstance(tasks, (str, bytes)):
        raise TaskValidationError("tasks must be a list")
    task_ids = set()
    for task in tasks:
        validate_task(task, require_contract=require_contract)
        task_id = task["id"]
        if task_id in task_ids:
            raise TaskValidationError(f"duplicate task id: {task_id}")
        task_ids.add(task_id)
