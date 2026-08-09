"""Run generated test binaries and compare outputs against expected values.

For each task that compiled:
  - execute generated/<task_id>/test_bin (prints one result line per case)
  - compare lines with task['tests'][i]['expected']
  - record per-test pass/fail + task-level verdict

Output: results/<task_id>.json (per-task), results/test_results.jsonl (rows)
"""
import json
import subprocess
import sys
import time
from pathlib import Path

from utils import REPO, load_pipeline_config, load_tasks, tasks_file_from


def _text(value: object) -> str:
    """Convert subprocess text or bytes values to a string."""
    if value is None:
        return ""
    elif isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _bounded_text(value: object) -> str:
    """Normalize and cap stored subprocess diagnostics."""
    return _text(value).strip()[:2000]


def compare_output(task: dict, stdout: str) -> dict:
    """Compare a test binary's stdout with the expected task results."""
    got_lines = [line.strip() for line in stdout.splitlines()]
    tests = task["tests"]
    results = []
    passed = 0
    for i, test in enumerate(tests):
        expected = str(test["expected"]).strip()
        got = got_lines[i] if i < len(got_lines) else "<no output>"
        ok = got == expected
        passed += int(ok)
        results.append({
            "case": i, "call": test["call"], "expected": expected,
            "got": got, "pass": ok,
        })

    extra_output = got_lines[len(tests):]
    if extra_output:
        verdict = "unexpected_output"
    elif passed == len(tests):
        verdict = "pass"
    else:
        verdict = "wrong_answer"
    return {
        "verdict": verdict,
        "tests": results,
        "passed": passed,
        "total": len(tests),
        "extra_output": extra_output,
    }


def run_task(task: dict, bin_path: Path, timeout_s: float) -> dict:
    t0 = time.time()
    try:
        proc = subprocess.run(
            [str(bin_path)], capture_output=True, text=True, timeout=timeout_s)
        elapsed = time.time() - t0
    except subprocess.TimeoutExpired as exc:
        return {
            "task_id": task["id"], "verdict": "timeout",
            "tests": [], "passed": 0, "total": len(task["tests"]),
            "extra_output": [], "elapsed_s": timeout_s,
            "stdout": _bounded_text(exc.stdout), "stderr": _bounded_text(exc.stderr),
        }
    except OSError as exc:
        return {
            "task_id": task["id"], "verdict": "runtime_error",
            "tests": [], "passed": 0, "total": len(task["tests"]),
            "extra_output": [], "elapsed_s": round(time.time() - t0, 3),
            "stdout": "", "stderr": _bounded_text(exc),
        }
    if proc.returncode != 0:
        return {
            "task_id": task["id"], "verdict": "runtime_error",
            "tests": [], "passed": 0, "total": len(task["tests"]),
            "elapsed_s": round(elapsed, 3),
            "extra_output": [], "stdout": _bounded_text(proc.stdout),
            "stderr": _bounded_text(proc.stderr),
        }

    stdout = _text(proc.stdout)
    comparison = compare_output(task, stdout)
    return {
        "task_id": task["id"],
        **comparison,
        "elapsed_s": round(elapsed, 3),
        "stdout": _bounded_text(stdout),
        "stderr": _bounded_text(proc.stderr),
    }


def main() -> int:
    cfg_path = REPO / "configs" / "qwen25coder7b.yaml"
    pipe = load_pipeline_config(cfg_path)
    tasks = load_tasks(tasks_file_from(pipe))
    gen_dir = REPO / pipe["generated_dir"]
    results_dir = REPO / pipe["results_dir"]
    results_dir.mkdir(parents=True, exist_ok=True)
    timeout_s = pipe.get("test_timeout_seconds", 5)

    rows = []
    for task in tasks:
        task_dir = gen_dir / task["id"]
        bin_path = task_dir / "test_bin"
        compile_path = task_dir / "compile.json"
        if not compile_path.exists() or not bin_path.exists():
            print(f"[skip] {task['id']} (not compiled)")
            continue
        compile_ok = json.loads(compile_path.read_text(encoding="utf-8")).get("compile_success")
        if not compile_ok:
            print(f"[skip] {task['id']} (compile failed)")
            continue
        res = run_task(task, bin_path, timeout_s)
        (results_dir / f"{task['id']}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append({"task_id": task["id"], "verdict": res["verdict"],
                     "passed": res["passed"], "total": res["total"]})
        print(f"[{res['verdict']:>13}] {task['id']}  {res['passed']}/{res['total']}")

    with open(results_dir / "test_results.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[done] {len(rows)} task(s) tested")
    return 0


if __name__ == "__main__":
    sys.exit(main())
