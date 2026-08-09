"""Aggregate results and compute benchmark metrics.

Metrics (plan §4.4):
  Compile@1     = compiled tasks / total tasks
  Functional@1  = tasks passing all tests / total tasks
  TestPassRate  = passed test cases / total test cases

Also records error taxonomy per task:
  compile_error / runtime_error / timeout / wrong_answer / pass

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


def main() -> int:
    cfg_path = REPO / "configs" / "qwen25coder7b.yaml"
    pipe = load_pipeline_config(cfg_path)
    tasks = load_tasks(tasks_file_from(pipe))
    task_map = {t["id"]: t for t in tasks}

    gen_dir = REPO / pipe["generated_dir"]
    results_dir = REPO / pipe["results_dir"]

    rows = []
    total_tests = 0
    passed_tests = 0
    for task in tasks:
        tid = task["id"]
        compile_path = gen_dir / tid / "compile.json"
        result_path = results_dir / f"{tid}.json"

        if not compile_path.exists():
            # no generation at all
            rows.append({
                "id": tid, "category": task.get("category", ""),
                "compile": "0", "functional": "0", "test_pass_rate": "0.0",
                "error_type": "no_generation", "note": "",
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
                "error_type": "compile_error", "note": note,
            })
            continue

        res = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
        verdict = res.get("verdict", "runtime_error")
        passed = res.get("passed", 0)
        total = res.get("total", len(task["tests"]))
        total_tests += total
        passed_tests += passed
        error_type = verdict if verdict in ERROR_ORDER else "runtime_error"
        rows.append({
            "id": tid, "category": task.get("category", ""),
            "compile": "1",
            "functional": "1" if is_functional_pass(verdict, passed, total) else "0",
            "test_pass_rate": f"{passed / total:.2f}" if total else "0.0",
            "error_type": error_type,
            "note": (res.get("stderr", "").splitlines() or [""])[-1][:200],
        })

    n = len(tasks)
    n_compile = sum(1 for r in rows if r["compile"] == "1")
    n_func = sum(1 for r in rows if r["functional"] == "1")
    compile_rate = n_compile / n if n else 0
    func_rate = n_func / n if n else 0
    test_pass_rate = passed_tests / total_tests if total_tests else 0

    err_counts = Counter(r["error_type"] for r in rows)
    by_cat = defaultdict(lambda: {"n": 0, "compile": 0, "functional": 0})
    for r in rows:
        c = by_cat[r["category"]]
        c["n"] += 1
        c["compile"] += int(r["compile"])
        c["functional"] += int(r["functional"])

    summary = {
        "total_tasks": n,
        "Compile@1": round(compile_rate, 4),
        "Functional@1": round(func_rate, 4),
        "TestPassRate": round(test_pass_rate, 4),
        "test_cases": {"passed": passed_tests, "total": total_tests},
        "error_distribution": dict(err_counts),
        "by_category": {
            cat: {
                "n": v["n"],
                "Compile@1": round(v["compile"] / v["n"], 4) if v["n"] else 0,
                "Functional@1": round(v["functional"] / v["n"], 4) if v["n"] else 0,
            } for cat, v in sorted(by_cat.items())
        },
    }

    csv_path = results_dir / "results.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "category", "compile",
                                          "functional", "test_pass_rate",
                                          "error_type", "note"])
        w.writeheader()
        w.writerows(rows)

    summary_path = results_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Compile@1     = {compile_rate:.4f} ({n_compile}/{n})")
    print(f"Functional@1  = {func_rate:.4f} ({n_func}/{n})")
    print(f"TestPassRate  = {test_pass_rate:.4f} ({passed_tests}/{total_tests})")
    print(f"errors        = {dict(err_counts)}")
    print(f"-> {csv_path}")
    print(f"-> {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
