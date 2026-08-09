"""Aggregate results and compute benchmark metrics.

Metrics (plan §4.4):
  Compile@1     = compiled tasks / total tasks
  Functional@1  = tasks passing all tests / total tasks
  TestPassRate  = passed test cases / total test cases

Also records error taxonomy per task:
  compile_error / runtime_error / timeout / wrong_answer / unexpected_output / pass

Output: results/results.csv, results/summary.json
"""
import argparse
import csv
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from run_context import file_sha256
from utils import REPO, load_pipeline_config, load_tasks, tasks_file_from

ERROR_ORDER = ["compile_error", "runtime_error", "timeout", "wrong_answer", "unexpected_output", "pass"]
SAFE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")


def load_quality_results(path: Path) -> dict:
    """Load a quality summary and return its rows keyed by safe task ID."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid quality summary JSON in {path}: {exc.msg}") from exc
    return _quality_results_from_payload(payload)


def _quality_results_from_payload(payload: object) -> dict:
    """Validate and map quality rows from one already-parsed payload."""
    if not isinstance(payload, dict):
        raise ValueError("quality summary payload must be an object")
    tasks = payload.get("tasks")
    if not isinstance(tasks, list):
        raise ValueError("quality summary tasks must be a list")

    quality_by_task = {}
    for index, row in enumerate(tasks):
        if not isinstance(row, dict):
            raise ValueError(f"quality summary tasks[{index}] must be an object")
        task_id = row.get("task_id")
        if not isinstance(task_id, str) or not SAFE_ID_RE.fullmatch(task_id):
            raise ValueError(
                f"quality summary tasks[{index}].task_id must be a nonempty safe "
                "single-component identifier"
            )
        if task_id in quality_by_task:
            raise ValueError(f"quality summary contains duplicate task_id: {task_id}")
        quality_by_task[task_id] = row
    return quality_by_task


def validate_run_id(run_id: str) -> str:
    """Return a safe single-component run ID or raise ValueError."""
    if not isinstance(run_id, str) or not SAFE_ID_RE.fullmatch(run_id):
        raise ValueError(
            "run ID must match [A-Za-z0-9][A-Za-z0-9_-]* and be a safe "
            "single-component identifier"
        )
    return run_id


def _read_json_object(path: Path, label: str) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"required {label} is missing: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {label} {path}: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} payload must be an object")
    return payload


def _require_matching_run_id(payload: dict, requested_run_id: str, label: str) -> None:
    recorded_run_id = payload.get("run_id")
    if recorded_run_id != requested_run_id:
        raise ValueError(
            f"{label} run_id must match requested {requested_run_id!r}; "
            f"found {recorded_run_id!r}"
        )


def _contained_run_path(results_dir: Path, run_id: str) -> Path:
    runs_dir = (results_dir / "runs").resolve()
    candidate = (runs_dir / validate_run_id(run_id)).resolve()
    try:
        candidate.relative_to(runs_dir)
    except ValueError as exc:
        raise ValueError("run directory escapes configured results/runs") from exc
    if not candidate.is_dir():
        raise FileNotFoundError(f"completed quality run does not exist: {candidate}")
    return candidate


def _write_json_exclusive(path: Path, value: dict) -> None:
    if path.exists():
        raise FileExistsError(f"summary already exists: {path}")
    serialized = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(serialized)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary_path, path)
        except FileExistsError as exc:
            raise FileExistsError(f"summary already exists: {path}") from exc
    finally:
        temporary_path.unlink(missing_ok=True)


def is_functional_pass(verdict: str, passed: int, total: int) -> bool:
    """Return whether a task completed all tests with a clean verdict."""
    return verdict == "pass" and passed == total


def summarize_rows(rows: list[dict], quality_by_task: dict | None = None) -> dict:
    """Aggregate benchmark metrics from evaluated task rows."""
    if quality_by_task is not None:
        expected_ids = []
        for index, row in enumerate(rows):
            task_id = row.get("id")
            if task_id is None or task_id == "":
                raise ValueError(f"quality metrics require a row id; missing id at row {index}")
            if task_id in expected_ids:
                raise ValueError(f"quality metrics found duplicate row id: {task_id}")
            expected_ids.append(task_id)

        expected_id_set = set(expected_ids)
        quality_id_set = set(quality_by_task)
        missing_ids = expected_id_set - quality_id_set
        unknown_ids = quality_id_set - expected_id_set
        if missing_ids or unknown_ids:
            details = []
            if missing_ids:
                details.append(f"missing IDs: {', '.join(map(str, sorted(missing_ids)))}")
            if unknown_ids:
                details.append(f"unknown IDs: {', '.join(map(str, sorted(unknown_ids)))}")
            raise ValueError(f"quality coverage mismatch ({'; '.join(details)})")

        for task_id in expected_ids:
            quality = quality_by_task[task_id]
            for flag in ("warning_free", "sanitizer_pass"):
                if flag not in quality:
                    raise ValueError(f"quality data for {task_id} is missing {flag}")
                if type(quality[flag]) is not bool:
                    raise ValueError(f"quality data for {task_id}: {flag} must be bool")

    total_tasks = len(rows)
    compiled_tasks = sum(int(row["compile"]) for row in rows)
    functional_tasks = sum(int(row["functional"]) for row in rows)
    passed_tests = sum(int(row.get("passed", 0)) for row in rows)
    total_tests = sum(int(row.get("total", 0)) for row in rows)

    by_category = defaultdict(lambda: {"n": 0, "compile": 0, "functional": 0})
    for row in rows:
        category = by_category[row["category"]]
        category["n"] += 1
        category["compile"] += int(row["compile"])
        category["functional"] += int(row["functional"])

    summary = {
        "total_tasks": total_tasks,
        "Compile@1": round(compiled_tasks / total_tasks, 4) if total_tasks else 0,
        "Functional@1": round(functional_tasks / total_tasks, 4) if total_tasks else 0,
        "TestPassRate": round(passed_tests / total_tests, 4) if total_tests else 0,
        "test_cases": {"passed": passed_tests, "total": total_tests},
        "error_distribution": dict(Counter(row["error_type"] for row in rows)),
        "by_category": {
            name: {
                "n": category["n"],
                "Compile@1": round(category["compile"] / category["n"], 4),
                "Functional@1": round(category["functional"] / category["n"], 4),
            }
            for name, category in sorted(by_category.items())
        },
    }
    if quality_by_task is not None:
        quality_tasks = len(expected_ids)
        summary.update({
            "quality_tasks": quality_tasks,
            "WarningFree@1": round(
                sum(quality_by_task[task_id]["warning_free"] for task_id in expected_ids) / quality_tasks, 4
            ) if quality_tasks else 0,
            "SanitizerPass@1": round(
                sum(quality_by_task[task_id]["sanitizer_pass"] for task_id in expected_ids) / quality_tasks, 4
            ) if quality_tasks else 0,
        })
    return summary


def _collect_rows(pipe: dict, tasks: list[dict], repo: Path) -> list[dict]:
    gen_dir = repo / pipe["generated_dir"]
    results_dir = repo / pipe["results_dir"]
    rows = []
    for task in tasks:
        tid = task["id"]
        compile_path = gen_dir / tid / "compile.json"
        result_path = results_dir / f"{tid}.json"

        if not compile_path.exists():
            # no generation at all
            rows.append({
                "id": tid, "category": task.get("category", ""),
                "compile": "0", "functional": "0", "test_pass_rate": "0.0",
                "error_type": "no_generation", "note": "", "passed": 0, "total": 0,
            })
            continue
        compile_info = json.loads(compile_path.read_text(encoding="utf-8"))
        compile_ok = compile_info.get("compile_success", False)
        if not compile_ok:
            note = compile_info.get("error", "").splitlines()
            note = (note[-1] if note else "")[:200]
            rows.append({
                "id": tid, "category": task.get("category", ""),
                "compile": "0", "functional": "0", "test_pass_rate": "0.0",
                "error_type": "compile_error", "note": note, "passed": 0, "total": 0,
            })
            continue

        res = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
        verdict = res.get("verdict", "runtime_error")
        passed = res.get("passed", 0)
        total = res.get("total", len(task["tests"]))
        error_type = verdict if verdict in ERROR_ORDER else "runtime_error"
        rows.append({
            "id": tid, "category": task.get("category", ""),
            "compile": "1",
            "functional": "1" if is_functional_pass(verdict, passed, total) else "0",
            "test_pass_rate": f"{passed / total:.2f}" if total else "0.0",
            "error_type": error_type,
            "note": (res.get("stderr", "").splitlines() or [""])[-1][:200],
            "passed": passed,
            "total": total,
        })
    return rows


def _run_baseline() -> int:
    cfg_path = REPO / "configs" / "qwen25coder7b.yaml"
    pipe = load_pipeline_config(cfg_path)
    tasks = load_tasks(tasks_file_from(pipe, REPO))

    results_dir = REPO / pipe["results_dir"]
    rows = _collect_rows(pipe, tasks, REPO)

    summary = summarize_rows(rows)
    n = summary["total_tasks"]
    n_compile = sum(1 for r in rows if r["compile"] == "1")
    n_func = sum(1 for r in rows if r["functional"] == "1")
    passed_tests = summary["test_cases"]["passed"]
    total_tests = summary["test_cases"]["total"]

    csv_path = results_dir / "results.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        csv_fields = ["id", "category", "compile", "functional", "test_pass_rate",
                      "error_type", "note"]
        w = csv.DictWriter(f, fieldnames=csv_fields)
        w.writeheader()
        w.writerows({field: row[field] for field in csv_fields} for row in rows)

    summary_path = results_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Compile@1     = {summary['Compile@1']:.4f} ({n_compile}/{n})")
    print(f"Functional@1  = {summary['Functional@1']:.4f} ({n_func}/{n})")
    print(f"TestPassRate  = {summary['TestPassRate']:.4f} ({passed_tests}/{total_tests})")
    print(f"errors        = {summary['error_distribution']}")
    print(f"-> {csv_path}")
    print(f"-> {summary_path}")
    return 0


def _run_quality(run_id: str) -> int:
    cfg_path = REPO / "configs" / "qwen25coder7b.yaml"
    pipe = load_pipeline_config(cfg_path)
    tasks_path = tasks_file_from(pipe, REPO)
    tasks = load_tasks(tasks_path)
    results_dir = REPO / pipe["results_dir"]
    run_dir = _contained_run_path(results_dir, run_id)
    summary_path = run_dir / "summary.json"
    if summary_path.exists():
        raise FileExistsError(f"summary already exists: {summary_path}")

    status = _read_json_object(run_dir / "status.json", "status.json")
    _require_matching_run_id(status, run_id, "status.json")
    if status.get("status") != "complete":
        raise ValueError(
            f"status.json status must be complete; found {status.get('status')!r}"
        )

    metadata = _read_json_object(run_dir / "metadata.json", "metadata.json")
    _require_matching_run_id(metadata, run_id, "metadata.json")
    recorded_tasks = metadata.get("tasks")
    if not isinstance(recorded_tasks, dict):
        raise ValueError("metadata.json tasks must be an object with a sha256 field")
    recorded_hash = recorded_tasks.get("sha256")
    current_hash = file_sha256(tasks_path)
    if recorded_hash != current_hash:
        raise ValueError(
            "metadata task hash does not match current configured tasks file "
            f"(recorded {recorded_hash!r}, current {current_hash})"
        )
    sanitizer_probe = metadata.get("sanitizer_probe")
    if (
        not isinstance(sanitizer_probe, dict)
        or sanitizer_probe.get("supported") is not True
    ):
        raise ValueError(
            "metadata sanitizer probe must be structured and report supported=true"
        )

    quality_path = run_dir / "quality_summary.json"
    quality_payload = _read_json_object(quality_path, "quality_summary.json")
    _require_matching_run_id(quality_payload, run_id, "quality_summary.json")
    quality_by_task = _quality_results_from_payload(quality_payload)
    rows = _collect_rows(pipe, tasks, REPO)
    summary = summarize_rows(rows, quality_by_task)
    _write_json_exclusive(summary_path, summary)

    print(f"Compile@1      = {summary['Compile@1']:.4f}")
    print(f"Functional@1   = {summary['Functional@1']:.4f}")
    print(f"TestPassRate   = {summary['TestPassRate']:.4f}")
    print(f"WarningFree@1  = {summary['WarningFree@1']:.4f}")
    print(f"SanitizerPass@1 = {summary['SanitizerPass@1']:.4f}")
    print(f"-> {summary_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Aggregate benchmark results and compute metrics."
    )
    parser.add_argument("--quality-run-id", default=None)
    args = parser.parse_args(argv)
    if args.quality_run_id is None:
        return _run_baseline()
    try:
        run_id = validate_run_id(args.quality_run_id)
        return _run_quality(run_id)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        print(f"[evaluate] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
