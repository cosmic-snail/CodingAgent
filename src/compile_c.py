"""Compile generated C code with a generated test harness.

For each task with generated code:
  1. strip any main() from the model code (models often add demo mains)
  2. build a harness.c: user code + main that runs every test case,
     printing one line per case via the task's result_format
  3. gcc harness.c -o <task>/test_bin

Output: generated/<task_id>/harness.c, test_bin, compile.json
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent

MAIN_RE = re.compile(r"\n(?:int|void)\s+main\s*\([^)]*\)\s*\{", re.DOTALL)


def strip_main(code: str) -> str:
    """Remove a main() definition from model code (anything from `int main(` on)."""
    m = MAIN_RE.search("\n" + code)
    if m:
        return code[: m.start()].rstrip()
    return code


def build_harness(task: dict, code: str) -> str:
    fmt = task.get("result_format", "%d")
    lines = [
        "#include <stdio.h>",
        "#include <stdlib.h>",
        "",
        "/* ---- generated model code ---- */",
        code.strip(),
        "",
        "/* ---- test harness ---- */",
        "int main(void) {",
    ]
    for i, test in enumerate(task["tests"]):
        setup = test.get("setup", "")
        call = test["call"]
        if setup:
            lines.append(f"    {{ /* case {i} */ {setup} printf(\"{fmt}\\n\", {call}); }}")
        else:
            lines.append(f"    {{ /* case {i} */ printf(\"{fmt}\\n\", {call}); }}")
    lines.append("    return 0;")
    lines.append("}")
    return "\n".join(lines)


def load_tasks(path: Path) -> list[dict]:
    tasks = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                tasks.append(json.loads(line))
    return tasks


def main() -> int:
    cfg_path = REPO / "configs" / "qwen25coder7b.yaml"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    pipe = cfg["pipeline"]
    tasks_file = REPO / pipe.get("tasks_file", "data/general_c/tasks.jsonl")
    tasks = load_tasks(tasks_file)

    cc = shutil.which("gcc") or shutil.which("cc")
    if not cc:
        print("[compile] ERROR: no C compiler found", file=sys.stderr)
        return 1
    flags = pipe.get("compile_flags", ["-std=c11", "-O0"])
    gen_dir = REPO / pipe["generated_dir"]

    n_ok = n_fail = 0
    for task in tasks:
        task_dir = gen_dir / task["id"]
        code_path = task_dir / "code.c"
        if not code_path.exists():
            print(f"[skip] {task['id']} (no code.c)")
            continue
        code = code_path.read_text(encoding="utf-8")
        code = strip_main(code)
        harness = build_harness(task, code)
        harness_path = task_dir / "harness.c"
        harness_path.write_text(harness, encoding="utf-8")
        bin_path = task_dir / "test_bin"

        proc = subprocess.run(
            [cc, *flags, str(harness_path), "-o", str(bin_path)],
            capture_output=True, text=True, timeout=120)
        result = {
            "task_id": task["id"],
            "compile_success": proc.returncode == 0,
            "returncode": proc.returncode,
            "warnings": proc.stderr.strip()[:2000],
        }
        if proc.returncode == 0:
            n_ok += 1
            print(f"[ok] {task['id']} compiled")
        else:
            n_fail += 1
            result["error"] = proc.stderr.strip()[:2000]
            print(f"[FAIL] {task['id']} compile error")
            print("  " + result["error"].splitlines()[-1] if result["error"] else "")
        (task_dir / "compile.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[done] compile: {n_ok} ok, {n_fail} fail / {len(tasks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
