"""Validation helpers for benchmark task definitions."""
import re
from collections.abc import Mapping
from typing import Any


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
_TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")


def _require_text(value: Any, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise TaskValidationError(f"{field} must be a non-empty string")


def _validate_contract(contract: Any) -> None:
    if not isinstance(contract, Mapping):
        raise TaskValidationError("contract must be an object")
    for field in CONTRACT_FIELDS:
        if field not in contract:
            raise TaskValidationError(f"contract.{field} is required")
        _require_text(contract[field], f"contract.{field}")


def _validate_task_schema(task: Mapping[str, Any], require_contract: bool) -> None:
    for field in GENERAL_FIELDS:
        if field not in task:
            raise TaskValidationError(f"{field} is required")

    for field in GENERAL_FIELDS:
        if field != "tests":
            _require_text(task[field], field)
    if not _TASK_ID_RE.fullmatch(task["id"]):
        raise TaskValidationError("id must be a safe single-component identifier")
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
        if "setup" in case and not isinstance(case["setup"], str):
            raise TaskValidationError(f"tests[{index}].setup must be a string")
        if "expected" not in case:
            raise TaskValidationError(f"tests[{index}].expected is required")
        if not isinstance(case["expected"], (str, int, float, bool)):
            raise TaskValidationError(f"tests[{index}].expected must be a JSON scalar")

    if "contract" in task:
        _validate_contract(task["contract"])
    elif require_contract:
        raise TaskValidationError("contract is required")


def _task_label(task: object) -> str:
    if isinstance(task, Mapping) and isinstance(task.get("id"), str):
        return f"task {task['id']}: "
    return ""


def validate_task(task: object, require_contract: bool = False) -> None:
    """Raise TaskValidationError unless *task* satisfies the benchmark schema."""
    if not isinstance(task, Mapping):
        raise TaskValidationError("task must be an object")
    try:
        _validate_task_schema(task, require_contract)
    except TaskValidationError as exc:
        raise TaskValidationError(f"{_task_label(task)}{exc}") from exc


def validate_tasks(
    tasks: list[Mapping[str, Any]],
    require_contract: bool = False,
    source_locations: list[str] | None = None,
) -> None:
    """Validate a task list, including identifiers and optional source locations."""
    if not isinstance(tasks, list):
        raise TaskValidationError("tasks must be a list")
    if source_locations is not None:
        if not isinstance(source_locations, list) or len(source_locations) != len(tasks):
            raise TaskValidationError("source_locations must match the task list")

    task_locations: dict[str, str | None] = {}
    for index, task in enumerate(tasks):
        location = source_locations[index] if source_locations is not None else None
        try:
            validate_task(task, require_contract=require_contract)
        except TaskValidationError as exc:
            prefix = f"{location}: " if location is not None else ""
            raise TaskValidationError(f"{prefix}{exc}") from exc

        task_id = task["id"]
        if task_id in task_locations:
            first_location = task_locations[task_id]
            if first_location is not None and location is not None:
                details = f" (first at {first_location}; duplicate at {location})"
            else:
                details = ""
            raise TaskValidationError(f"duplicate task id: {task_id}{details}")
        task_locations[task_id] = location
