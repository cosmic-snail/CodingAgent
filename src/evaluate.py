"""Aggregate results and compute benchmark metrics.

Metrics (plan §4.4):
  Compile@1     = compiled tasks / total tasks
  Functional@1  = tasks passing all tests / total tasks
  TestPassRate  = passed test cases / total test cases

Also records error taxonomy per task:
  compile_error / runtime_error / timeout / wrong_answer / unexpected_output / pass

Output: results/results.csv, results/summary.json
"""
import csv
import json
import sys
from collections import Counter, defaultdict

from utils import REPO, load_pipeline_config, load_tasks, tasks_file_from

ERROR_ORDER = ["compile_error", "runtime_error", "timeout", "wrong_answer", "unexpected_output", "pass"]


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


def main() -> int:
    cfg_path = REPO / "configs" / "qwen25coder7b.yaml"
    pipe = load_pipeline_config(cfg_path)
    tasks = load_tasks(tasks_file_from(pipe))

    gen_dir = REPO / pipe["generated_dir"]
    results_dir = REPO / pipe["results_dir"]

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


if __name__ == "__main__":
    sys.exit(main())
