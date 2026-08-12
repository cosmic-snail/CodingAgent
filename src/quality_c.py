"""Independent C quality assessment for a fixed, reviewed local corpus.

This module is NOT a security sandbox.  It executes generated native code only in
a disposable, controlled workspace that contains no sensitive credentials.  The
scratch directory, minimal environment, resource limits, and process-group cleanup
implemented here reduce accidental impact but do not provide filesystem or network
isolation.  Full isolation is deferred to a separate, independent isolation project.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path

try:
    import resource
except ImportError:  # pragma: no cover - unavailable on non-POSIX platforms
    resource = None

from compile_c import build_harness, strip_main
from run_context import collect_run_metadata, make_run_id, write_run_metadata
from utils import REPO, load_config, load_tasks, tasks_file_from


COMPILE_TIMEOUT_SECONDS = 120
OUTPUT_LIMIT = 4000
EVIDENCE_RADIUS = 160
RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
SANITIZER_MARKERS = (
    (b"addresssanitizer", "address_sanitizer"),
    (b"undefinedbehaviorsanitizer", "undefined_behavior_sanitizer"),
    (b"runtime error:", "undefined_behavior_sanitizer"),
)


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


class _BoundedStream:
    """Drain a byte stream while retaining only a bounded prefix and marker window."""

    def __init__(self, scan_markers: bool = False):
        self._stored = bytearray()
        self._total = 0
        self._scan_markers = scan_markers
        self._tail = b""
        self.finding_reason: str | None = None
        self.evidence = ""

    def feed(self, chunk: bytes) -> None:
        self._total += len(chunk)
        remaining = OUTPUT_LIMIT - len(self._stored)
        if remaining > 0:
            self._stored.extend(chunk[:remaining])
        if not self._scan_markers or self.finding_reason is not None:
            return

        searchable = self._tail + chunk
        lowered = searchable.lower()
        matches = []
        for marker, reason in SANITIZER_MARKERS:
            position = lowered.find(marker)
            if position >= 0:
                matches.append((position, marker, reason))
        if matches:
            position, marker, reason = min(matches, key=lambda item: item[0])
            start = max(0, position - EVIDENCE_RADIUS)
            end = min(
                len(searchable), position + len(marker) + EVIDENCE_RADIUS
            )
            self.finding_reason = reason
            self.evidence = _text(searchable[start:end]).strip()
        tail_size = EVIDENCE_RADIUS + max(len(marker) for marker, _ in SANITIZER_MARKERS)
        self._tail = searchable[-tail_size:]

    @property
    def text(self) -> str:
        return _text(bytes(self._stored)).strip()

    @property
    def truncated(self) -> bool:
        return self._total > len(self._stored)


def _resource_specs(timeout_s: float) -> list[tuple[int, int]]:
    if resource is None:
        return []
    requested = [
        ("RLIMIT_CPU", max(1, math.ceil(timeout_s) + 1)),
        ("RLIMIT_AS", 64 * 1024**4),
        ("RLIMIT_FSIZE", 16 * 1024**2),
        ("RLIMIT_NOFILE", 64),
    ]
    # Apple Clang starts its linker via posix_spawn; macOS rejects that child
    # under this cap even when the requested process count is otherwise safe.
    if sys.platform != "darwin":
        requested.append(("RLIMIT_NPROC", 512))
    specs = []
    for name, limit in requested:
        resource_id = getattr(resource, name, None)
        if resource_id is None:
            continue
        _soft, hard = resource.getrlimit(resource_id)
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        specs.append((resource_id, int(limit)))
    return specs


def execution_protections(timeout_s: float) -> dict:
    """Describe the local mitigations used without claiming sandbox isolation."""
    supported_limits = []
    if resource is not None:
        enabled_ids = {resource_id for resource_id, _limit in _resource_specs(timeout_s)}
        for name in ("RLIMIT_CPU", "RLIMIT_AS", "RLIMIT_FSIZE", "RLIMIT_NPROC", "RLIMIT_NOFILE"):
            if getattr(resource, name, None) in enabled_ids:
                supported_limits.append(name)
    return {
        "security_sandbox": False,
        "scratch_cwd": True,
        "minimal_environment": True,
        "process_group_cleanup": os.name == "posix",
        "resource_limits": {
            "available": resource is not None,
            "supported": supported_limits,
            "unavailable": resource is None,
            "timeout_seconds": timeout_s,
        },
        "limitation": (
            "No filesystem or network isolation; use only the fixed reviewed corpus "
            "in a disposable workspace without sensitive credentials. Full isolation "
            "is deferred to an independent isolation project."
        ),
    }


def _limit_resources(timeout_s: float):
    specs = _resource_specs(timeout_s)
    if not specs:
        return None

    def apply_limits() -> None:
        for resource_id, limit in specs:
            resource.setrlimit(resource_id, (limit, limit))

    return apply_limits


def _minimal_environment(
    extra: Mapping[str, str] | str | None, scratch: Path
) -> dict[str, str]:
    environment = {
        "PATH": os.defpath,
        "LANG": "C",
        "LC_ALL": "C",
        "TMPDIR": str(scratch),
    }
    if extra is None:
        return environment
    if isinstance(extra, str):
        assignments = (item.strip() for item in extra.split(";"))
        for assignment in assignments:
            if not assignment:
                continue
            key, separator, value = assignment.partition("=")
            if not separator or not key.strip():
                raise ValueError(f"invalid runtime environment assignment: {assignment}")
            environment[key.strip()] = value.strip()
        return environment
    environment.update({str(key): str(value) for key, value in extra.items()})
    return environment


def _drain(stream, capture: _BoundedStream) -> None:
    try:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            capture.feed(chunk)
    finally:
        stream.close()


def _terminate_process_group(process: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 0.2
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:  # pragma: no cover - Windows fallback is explicit but not exercised here
        process.terminate()
        try:
            process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            process.kill()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=1)


def _run_capped_process(
    command: list[str],
    timeout_s: float,
    environment: Mapping[str, str] | str | None = None,
    scan_sanitizer_stderr: bool = False,
) -> dict:
    stdout_capture = _BoundedStream()
    stderr_capture = _BoundedStream(scan_markers=scan_sanitizer_stderr)
    with tempfile.TemporaryDirectory(prefix="quality-c-exec-") as directory:
        scratch = Path(directory)
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=scratch,
                env=_minimal_environment(environment, scratch),
                start_new_session=os.name == "posix",
                preexec_fn=_limit_resources(timeout_s) if os.name == "posix" else None,
            )
        except OSError as exc:
            return {
                "returncode": None,
                "timed_out": False,
                "spawn_error": _bounded(exc),
                "stdout": "",
                "stderr": "",
                "stdout_truncated": False,
                "stderr_truncated": False,
                "finding_reason": None,
                "evidence": "",
            }

        stdout_thread = threading.Thread(
            target=_drain, args=(process.stdout, stdout_capture), daemon=True
        )
        stderr_thread = threading.Thread(
            target=_drain, args=(process.stderr, stderr_capture), daemon=True
        )
        stdout_thread.start()
        stderr_thread.start()
        timed_out = False
        try:
            process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        _terminate_process_group(process)
        stdout_thread.join(timeout=2)
        stderr_thread.join(timeout=2)
        if stdout_thread.is_alive() or stderr_thread.is_alive():
            _terminate_process_group(process)
            stdout_thread.join(timeout=1)
            stderr_thread.join(timeout=1)
        return {
            "returncode": process.returncode,
            "timed_out": timed_out,
            "spawn_error": "",
            "stdout": stdout_capture.text,
            "stderr": stderr_capture.text,
            "stdout_truncated": stdout_capture.truncated,
            "stderr_truncated": stderr_capture.truncated,
            "finding_reason": stderr_capture.finding_reason,
            "evidence": stderr_capture.evidence,
        }


def compile_source(
    compiler: str,
    source: str,
    binary: Path,
    flags: list[str],
    *,
    compile_only: bool = False,
) -> dict:
    """Write and compile one C source file, retaining bounded diagnostics."""
    binary = Path(binary).resolve()
    binary.parent.mkdir(parents=True, exist_ok=True)
    source_path = binary.with_suffix(".c")
    source_path.write_text(source, encoding="utf-8")
    command = [compiler, *flags]
    if compile_only:
        command.append("-c")
    command.extend([str(source_path), "-o", str(binary)])
    execution = _run_capped_process(command, COMPILE_TIMEOUT_SECONDS)
    diagnostics = _diagnostics(execution["stdout"], execution["stderr"])
    combined_diagnostic_length = (
        len(execution["stdout"])
        + len(execution["stderr"])
        + int(bool(execution["stdout"] and execution["stderr"]))
    )
    if execution["spawn_error"]:
        diagnostics = execution["spawn_error"]
    if execution["timed_out"] and not diagnostics:
        diagnostics = f"compiler timed out after {COMPILE_TIMEOUT_SECONDS} seconds"
    compile_success = (
        not execution["timed_out"]
        and not execution["spawn_error"]
        and execution["returncode"] == 0
    )
    verdict = (
        "timeout"
        if execution["timed_out"]
        else "pass" if compile_success else "compile_error"
    )
    return {
        "compile_success": compile_success,
        "returncode": None if execution["timed_out"] else execution["returncode"],
        "warning_free": compile_success and not diagnostics,
        "diagnostics": diagnostics,
        "diagnostics_truncated": bool(
            execution["stdout_truncated"]
            or execution["stderr_truncated"]
            or combined_diagnostic_length > OUTPUT_LIMIT
        ),
        "verdict": verdict,
    }


def compile_object(
    compiler: str, source: str, object_path: Path, flags: list[str]
) -> dict:
    """Compile model code alone as an object and classify strict diagnostics."""
    result = compile_source(
        compiler, source, object_path, flags, compile_only=True
    )
    if result["compile_success"] and not result["warning_free"]:
        result["verdict"] = "strict_warning_finding"
    return result


def _stable_runtime_result(
    verdict: str,
    sanitizer_pass: bool = False,
    returncode: int | None = None,
    stdout: str = "",
    stderr: str = "",
    finding_reason: str | None = None,
    evidence: str = "",
    stdout_truncated: bool = False,
    stderr_truncated: bool = False,
) -> dict:
    return {
        "verdict": verdict,
        "sanitizer_pass": sanitizer_pass,
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "finding_reason": finding_reason,
        "evidence": evidence,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
    }


def _sanitizer_compile_failure_result(compile_result: dict) -> dict:
    timed_out = compile_result["verdict"] == "timeout"
    return _stable_runtime_result(
        "sanitizer_compile_timeout" if timed_out else "sanitizer_compile_error",
        returncode=compile_result["returncode"],
        finding_reason="compile_timeout" if timed_out else "compile_error",
        stderr=compile_result["diagnostics"],
        stderr_truncated=compile_result["diagnostics_truncated"],
    )


def probe_sanitizer(
    compiler: str,
    flags: list[str],
    runtime_env: Mapping[str, str] | str | None,
    timeout_s: float = 5,
) -> dict:
    """Build and run a minimal sanitizer program, preserving probe evidence."""
    with tempfile.TemporaryDirectory() as directory:
        compile_result = compile_source(
            compiler,
            "int main(void) { return 0; }\n",
            Path(directory) / "sanitizer_probe",
            flags,
        )
        if compile_result["compile_success"]:
            run_result = run_sanitized_binary(
                Path(directory) / "sanitizer_probe", timeout_s, runtime_env
            )
        else:
            run_result = _sanitizer_compile_failure_result(compile_result)
    supported = bool(
        compile_result["compile_success"] and run_result["verdict"] == "pass"
    )
    return {
        "supported": supported,
        "verdict": "supported" if supported else run_result["verdict"],
        "compile": compile_result,
        "run": run_result,
        "execution_protections": execution_protections(timeout_s),
    }


def probe_sanitizer_support(compiler: str, flags: list[str]) -> bool:
    """Compatibility wrapper returning only structured probe support status."""
    return bool(probe_sanitizer(compiler, flags, {}, timeout_s=5)["supported"])


def run_sanitized_binary(
    binary: Path,
    timeout_s: float,
    runtime_env: Mapping[str, str] | str | None,
) -> dict:
    """Execute a sanitizer build and classify findings, failures, and timeouts."""
    execution = _run_capped_process(
        [str(Path(binary).resolve())],
        timeout_s,
        environment=runtime_env,
        scan_sanitizer_stderr=True,
    )
    common = {
        "stdout": execution["stdout"],
        "stderr": execution["stderr"],
        "evidence": execution["evidence"],
        "stdout_truncated": execution["stdout_truncated"],
        "stderr_truncated": execution["stderr_truncated"],
    }
    if execution["timed_out"]:
        return _stable_runtime_result("timeout", finding_reason="timeout", **common)
    if execution["spawn_error"]:
        common["stderr"] = execution["spawn_error"]
        return _stable_runtime_result(
            "runtime_error", finding_reason="execution_error", **common
        )
    if execution["finding_reason"] is not None:
        return _stable_runtime_result(
            "sanitizer_finding",
            returncode=execution["returncode"],
            finding_reason=execution["finding_reason"],
            **common,
        )
    if execution["returncode"] != 0:
        return _stable_runtime_result(
            "runtime_error",
            returncode=execution["returncode"],
            finding_reason="nonzero_exit",
            **common,
        )
    return _stable_runtime_result(
        "pass",
        sanitizer_pass=True,
        returncode=0,
        finding_reason=None,
        **common,
    )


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
    source_path: Path | None = None,
) -> dict:
    """Assess one generated solution without touching its original source file."""
    task_dir = Path(task_dir)
    task_dir.mkdir(parents=True, exist_ok=False)
    if source_path is None:
        source_bytes = code.encode("utf-8")
    else:
        source_path = Path(source_path)
        source_bytes = source_path.read_bytes()
        if source_bytes.decode("utf-8") != code:
            raise RuntimeError("generated source changed before assessment")
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    (task_dir / "source_snapshot.c").write_bytes(source_bytes)

    model_code = strip_main(code)
    strict = compile_object(
        compiler, model_code, task_dir / "strict_model.o", strict_flags
    )
    harness = build_harness(task, model_code)

    if not sanitizer_supported:
        sanitizer_compile = {
            "compile_success": False,
            "returncode": None,
            "warning_free": False,
            "diagnostics": "",
            "diagnostics_truncated": False,
            "verdict": "sanitizer_unsupported",
        }
        sanitizer_run = _stable_runtime_result("sanitizer_unsupported")
    else:
        sanitizer_compile = compile_source(
            compiler, harness, task_dir / "sanitizer_bin", sanitizer_flags
        )
        if sanitizer_compile["compile_success"]:
            sanitizer_run = run_sanitized_binary(
                task_dir / "sanitizer_bin", timeout_s, runtime_env
            )
        else:
            sanitizer_run = _sanitizer_compile_failure_result(sanitizer_compile)

    if source_path is None:
        source_sha256_after = source_sha256
    else:
        source_sha256_after = hashlib.sha256(source_path.read_bytes()).hexdigest()
    if source_sha256_after != source_sha256:
        raise RuntimeError(f"generated source mutated during assessment: {source_path}")

    strict_verdict = strict["verdict"]
    sanitizer_verdict = sanitizer_run["verdict"]
    findings = [
        verdict
        for verdict in (strict_verdict, sanitizer_verdict)
        if verdict != "pass"
    ]
    overall_verdict = (
        strict_verdict if strict_verdict != "pass" else sanitizer_verdict
    )

    return {
        "task_id": task["id"],
        "strict_verdict": strict_verdict,
        "sanitizer_verdict": sanitizer_verdict,
        "verdict": overall_verdict,
        "findings": findings,
        "warning_free": bool(strict["warning_free"]),
        "sanitizer_pass": bool(sanitizer_run["sanitizer_pass"]),
        "source_sha256": source_sha256,
        "source_sha256_after": source_sha256_after,
        "source_integrity": True,
        "source_snapshot": "source_snapshot.c",
        "strict": strict,
        "sanitizer": {
            "supported": bool(sanitizer_supported),
            "compile": sanitizer_compile,
            "run": sanitizer_run,
        },
    }


def _write_json_atomic(path: Path, value: object) -> None:
    serialized = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(serialized)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def validate_run_id(run_id: str) -> str:
    """Return a safe single-component run ID or raise ValueError."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ValueError(
            "run ID must match [A-Za-z0-9][A-Za-z0-9_-]* and be one path component"
        )
    return run_id


def _contained_run_path(runs_dir: Path, run_id: str) -> Path:
    validated = validate_run_id(run_id)
    resolved_runs = runs_dir.resolve()
    candidate = (resolved_runs / validated).resolve()
    try:
        candidate.relative_to(resolved_runs)
    except ValueError as exc:  # defensive containment check beyond the ID regex
        raise ValueError("run directory escapes configured results/runs") from exc
    return candidate


def _summary_row(result: dict) -> dict:
    return {
        "task_id": result["task_id"],
        "warning_free": bool(result["warning_free"]),
        "sanitizer_pass": bool(result["sanitizer_pass"]),
        "strict_verdict": result["strict_verdict"],
        "sanitizer_verdict": result["sanitizer_verdict"],
        "verdict": result["verdict"],
        "findings": list(result["findings"]),
    }


def _run_cli(config_path: Path, run_id: str) -> int:
    run_id = validate_run_id(run_id)
    config = load_config(config_path)
    pipeline = config["pipeline"]
    quality = config["quality"]
    tasks_path = tasks_file_from(pipeline, REPO)
    tasks = load_tasks(tasks_path)

    runs_dir = REPO / pipeline["results_dir"] / "runs"
    final_run_dir = _contained_run_path(runs_dir, run_id)
    if final_run_dir.exists():
        raise FileExistsError(f"run directory already exists: {final_run_dir}")

    compiler = shutil.which("cc") or shutil.which("gcc")
    if not compiler:
        raise RuntimeError("no C compiler found (tried cc and gcc)")

    strict_flags = list(quality["strict_flags"])
    sanitizer_flags = list(quality["sanitizer_flags"])
    runtime_env = quality.get("runtime_env", {})
    sanitizer_probe = probe_sanitizer(
        compiler,
        sanitizer_flags,
        runtime_env,
        timeout_s=float(pipeline.get("test_timeout_seconds", 5)),
    )
    sanitizer_supported = sanitizer_probe["supported"]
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
    metadata["sanitizer_probe"] = sanitizer_probe

    runs_dir.mkdir(parents=True, exist_ok=True)
    staging_dir = runs_dir / f".{run_id}.staging-{uuid.uuid4().hex}"
    staging_dir.mkdir(exist_ok=False)
    _write_json_atomic(
        staging_dir / "status.json", {"run_id": run_id, "status": "running"}
    )

    generated_dir = REPO / pipeline["generated_dir"]
    quality_dir = staging_dir / "quality"
    timeout_s = float(pipeline.get("test_timeout_seconds", 5))
    rows = []
    try:
        write_run_metadata(staging_dir, metadata)
        for task in tasks:
            task_id = task["id"]
            code_path = generated_dir / task_id / "code.c"
            if not code_path.is_file():
                rows.append({
                    "task_id": task_id,
                    "warning_free": False,
                    "sanitizer_pass": False,
                    "strict_verdict": "no_generation",
                    "sanitizer_verdict": "no_generation",
                    "verdict": "no_generation",
                    "findings": ["no_generation"],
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
                source_path=code_path,
            )
            _write_json_atomic(quality_dir / task_id / "quality.json", result)
            rows.append(_summary_row(result))
            print(
                f"[assessed] {task_id} warning_free={result['warning_free']} "
                f"sanitizer_pass={result['sanitizer_pass']}"
            )

        _write_json_atomic(
            staging_dir / "quality_summary.json",
            {"run_id": run_id, "tasks": rows},
        )
        _write_json_atomic(
            staging_dir / "status.json",
            {"run_id": run_id, "status": "complete", "tasks": len(rows)},
        )
        if final_run_dir.exists():
            raise FileExistsError(f"run directory already exists: {final_run_dir}")
        staging_dir.rename(final_run_dir)
    except Exception as exc:
        try:
            _write_json_atomic(
                staging_dir / "status.json",
                {
                    "run_id": run_id,
                    "status": "failed",
                    "error": _bounded(exc),
                    "tasks_completed": len(rows),
                },
            )
        except OSError:
            pass
        raise

    print(f"[done] quality: {len(rows)} task(s) -> {final_run_dir}")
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
