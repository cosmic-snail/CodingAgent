"""Independent strict-warning and sanitizer assessment for generated C code."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from compile_c import build_harness, strip_main
from run_context import collect_run_metadata, make_run_id, write_run_metadata
from utils import REPO, load_config, load_tasks, tasks_file_from


COMPILE_TIMEOUT_SECONDS = 120
OUTPUT_LIMIT = 4000


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _bounded(value: object) -> str:
    return _text(value).strip()[:OUTPUT_LIMIT]


def _diagnostics(stdout: object, stderr: object) -> str:
    return "\n".join(
        part for part in (_bounded(stderr), _bounded(stdout)) if part
    )[:OUTPUT_LIMIT]


def compile_source(
    compiler: str, source: str, binary: Path, flags: list[str]
) -> dict:
    """Write and compile one C source file, retaining bounded diagnostics."""
    binary = Path(binary)
    binary.parent.mkdir(parents=True, exist_ok=True)
    source_path = binary.with_suffix(".c")
    source_path.write_text(source, encoding="utf-8")
    try:
        completed = subprocess.run(
            [compiler, *flags, str(source_path), "-o", str(binary)],
            capture_output=True,
            text=True,
            timeout=COMPILE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        diagnostics = _diagnostics(exc.stdout, exc.stderr)
        if not diagnostics:
            diagnostics = f"compiler timed out after {COMPILE_TIMEOUT_SECONDS} seconds"
        return {
            "compile_success": False,
            "returncode": None,
            "warning_free": False,
            "diagnostics": diagnostics,
            "verdict": "timeout",
        }
    except OSError as exc:
        return {
            "compile_success": False,
            "returncode": None,
            "warning_free": False,
            "diagnostics": _bounded(exc),
            "verdict": "compile_error",
        }

    diagnostics = _diagnostics(completed.stdout, completed.stderr)
    compile_success = completed.returncode == 0
    return {
        "compile_success": compile_success,
        "returncode": completed.returncode,
        "warning_free": compile_success and not diagnostics,
        "diagnostics": diagnostics,
        "verdict": "pass" if compile_success else "compile_error",
    }


def probe_sanitizer_support(compiler: str, flags: list[str]) -> bool:
    """Return whether the compiler can build a minimal program with the flags."""
    with tempfile.TemporaryDirectory() as directory:
        result = compile_source(
            compiler,
            "int main(void) { return 0; }\n",
            Path(directory) / "sanitizer_probe",
            flags,
        )
    return bool(result["compile_success"])


def _runtime_environment(runtime_env: Mapping[str, str] | str | None) -> dict[str, str]:
    environment = os.environ.copy()
    if runtime_env is None:
        return environment
    if isinstance(runtime_env, str):
        assignments = (item.strip() for item in runtime_env.split(";"))
        for assignment in assignments:
            if not assignment:
                continue
            key, separator, value = assignment.partition("=")
            if not separator or not key.strip():
                raise ValueError(f"invalid runtime environment assignment: {assignment}")
            environment[key.strip()] = value.strip()
        return environment
    environment.update({str(key): str(value) for key, value in runtime_env.items()})
    return environment


def run_sanitized_binary(
    binary: Path,
    timeout_s: float,
    runtime_env: Mapping[str, str] | str | None,
) -> dict:
    """Execute a sanitizer build and classify findings, failures, and timeouts."""
    try:
        completed = subprocess.run(
            [str(binary)],
            capture_output=True,
            timeout=timeout_s,
            env=_runtime_environment(runtime_env),
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "verdict": "timeout",
            "sanitizer_pass": False,
            "returncode": None,
            "stdout": _bounded(exc.stdout),
            "stderr": _bounded(exc.stderr),
        }
    except OSError as exc:
        return {
            "verdict": "runtime_error",
            "sanitizer_pass": False,
            "returncode": None,
            "stdout": "",
            "stderr": _bounded(exc),
        }

    combined = f"{_text(completed.stdout)}\n{_text(completed.stderr)}".lower()
    sanitizer_marker = any(
        marker in combined
        for marker in (
            "addresssanitizer",
            "undefinedbehaviorsanitizer",
            "runtime error:",
        )
    )
    sanitizer_pass = completed.returncode == 0 and not sanitizer_marker
    stdout = _bounded(completed.stdout)
    stderr = _bounded(completed.stderr)
    return {
        "verdict": "pass" if sanitizer_pass else "sanitizer_finding",
        "sanitizer_pass": sanitizer_pass,
        "returncode": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }


def assess_task(
    task: dict,
    code: str,
    task_dir: Path,
    compiler: str,
    strict_flags: list[str],
    sanitizer_flags: list[str],
    sanitizer_supported: bool,
    timeout_s: float,
    runtime_env: Mapping[str, str] | str | None,
) -> dict:
    """Assess one generated solution without touching its original source file."""
    task_dir = Path(task_dir)
    task_dir.mkdir(parents=True, exist_ok=False)
    harness = build_harness(task, strip_main(code))
    strict = compile_source(
        compiler, harness, task_dir / "strict_bin", strict_flags
    )

    if not sanitizer_supported:
        sanitizer_compile = {
            "compile_success": False,
            "returncode": None,
            "warning_free": False,
            "diagnostics": "",
            "verdict": "sanitizer_unsupported",
        }
        sanitizer_run = {
            "verdict": "sanitizer_unsupported",
            "sanitizer_pass": False,
            "returncode": None,
            "stdout": "",
            "stderr": "",
        }
    else:
        sanitizer_compile = compile_source(
            compiler, harness, task_dir / "sanitizer_bin", sanitizer_flags
        )
        if sanitizer_compile["compile_success"]:
            sanitizer_run = run_sanitized_binary(
                task_dir / "sanitizer_bin", timeout_s, runtime_env
            )
        else:
            sanitizer_run = {
                "verdict": "sanitizer_compile_error",
                "sanitizer_pass": False,
                "returncode": sanitizer_compile["returncode"],
                "stdout": "",
                "stderr": sanitizer_compile["diagnostics"],
            }

    return {
        "task_id": task["id"],
        "verdict": sanitizer_run["verdict"],
        "warning_free": bool(strict["warning_free"]),
        "sanitizer_pass": bool(sanitizer_run["sanitizer_pass"]),
        "strict": strict,
        "sanitizer": {
            "supported": bool(sanitizer_supported),
            "compile": sanitizer_compile,
            "run": sanitizer_run,
        },
    }


def _write_json_exclusive(path: Path, value: object) -> None:
    serialized = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    with path.open("x", encoding="utf-8") as output:
        output.write(serialized)


def _run_cli(config_path: Path, run_id: str) -> int:
    config = load_config(config_path)
    pipeline = config["pipeline"]
    quality = config["quality"]
    tasks_path = tasks_file_from(pipeline, REPO)
    tasks = load_tasks(tasks_path)

    run_dir = REPO / pipeline["results_dir"] / "runs" / run_id
    if run_dir.exists():
        raise FileExistsError(f"run directory already exists: {run_dir}")

    compiler = shutil.which("cc") or shutil.which("gcc")
    if not compiler:
        raise RuntimeError("no C compiler found (tried cc and gcc)")

    strict_flags = list(quality["strict_flags"])
    sanitizer_flags = list(quality["sanitizer_flags"])
    runtime_env = quality.get("runtime_env", {})
    sanitizer_supported = probe_sanitizer_support(compiler, sanitizer_flags)
    metadata = collect_run_metadata(
        run_id,
        config_path,
        tasks_path,
        compiler,
        list(pipeline.get("compile_flags", [])),
        strict_flags,
        sanitizer_flags,
    )
    metadata["sanitizer_supported"] = sanitizer_supported

    run_dir.mkdir(parents=True, exist_ok=False)
    write_run_metadata(run_dir, metadata)

    generated_dir = REPO / pipeline["generated_dir"]
    quality_dir = run_dir / "quality"
    timeout_s = float(pipeline.get("test_timeout_seconds", 5))
    rows = []
    for task in tasks:
        task_id = task["id"]
        code_path = generated_dir / task_id / "code.c"
        if not code_path.is_file():
            rows.append({
                "task_id": task_id,
                "warning_free": False,
                "sanitizer_pass": False,
                "verdict": "no_generation",
            })
            print(f"[no_generation] {task_id}")
            continue

        result = assess_task(
            task=task,
            code=code_path.read_text(encoding="utf-8"),
            task_dir=quality_dir / task_id,
            compiler=compiler,
            strict_flags=strict_flags,
            sanitizer_flags=sanitizer_flags,
            sanitizer_supported=sanitizer_supported,
            timeout_s=timeout_s,
            runtime_env=runtime_env,
        )
        _write_json_exclusive(quality_dir / task_id / "quality.json", result)
        rows.append({
            "task_id": task_id,
            "warning_free": result["warning_free"],
            "sanitizer_pass": result["sanitizer_pass"],
            "verdict": result["verdict"],
        })
        print(
            f"[assessed] {task_id} warning_free={result['warning_free']} "
            f"sanitizer_pass={result['sanitizer_pass']}"
        )

    _write_json_exclusive(
        run_dir / "quality_summary.json", {"run_id": run_id, "tasks": rows}
    )
    print(f"[done] quality: {len(rows)} task(s) -> {run_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Assess generated C code with strict warnings and sanitizers."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=REPO / "configs" / "qwen25coder7b.yaml",
    )
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)
    run_id = args.run_id if args.run_id is not None else make_run_id()
    try:
        return _run_cli(args.config, run_id)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        print(f"[quality] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
