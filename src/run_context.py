"""Create and persist reproducible experiment run metadata."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


REPO = Path(__file__).resolve().parent.parent
COMMAND_TIMEOUT_SECONDS = 10


def make_run_id(now: Optional[datetime] = None) -> str:
    """Return a UTC identifier; same-second collisions are rejected on metadata write."""
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def file_sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file without loading it all into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command_output(command: list[str]) -> str:
    """Run a command and return its standard output without surrounding whitespace."""
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    ).stdout.strip()


def _combined_command_output(command: list[str]) -> str:
    """Run a command and return combined output without surrounding whitespace."""
    return subprocess.run(
        command,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    ).stdout.strip()


def _git_status_output(command: list[str]) -> str:
    """Return porcelain status while preserving its leading status columns."""
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
    ).stdout.rstrip("\r\n")


def _recorded_input_path(path: Path) -> tuple[Path, str]:
    """Resolve an input and return both its absolute and stable display paths."""
    resolved = Path(path).resolve()
    try:
        display = str(resolved.relative_to(REPO))
    except ValueError:
        display = str(resolved)
    return resolved, display


def collect_run_metadata(
    run_id: str,
    config_path: Path,
    tasks_path: Path,
    compiler: str,
    baseline_flags: list[str],
    strict_flags: list[str],
    sanitizer_flags: list[str],
    require_clean: bool = True,
) -> dict:
    """Collect the versioned inputs and toolchain used for one experiment run."""
    git_status = _git_status_output(
        ["git", "-C", str(REPO), "status", "--porcelain=v1", "--untracked-files=all"]
    )
    if git_status and require_clean:
        raise RuntimeError("repository is dirty; commit or remove source changes before a run")
    resolved_config, recorded_config = _recorded_input_path(config_path)
    resolved_tasks, recorded_tasks = _recorded_input_path(tasks_path)
    located_compiler = shutil.which(compiler) or compiler
    resolved_compiler = Path(located_compiler).resolve()
    version_output = _combined_command_output([located_compiler, "--version"])
    if not version_output:
        raise RuntimeError("compiler --version produced no output")
    compiler_path = str(located_compiler)
    compiler_version = version_output.splitlines()[0]
    return {
        "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "git_commit": command_output(["git", "-C", str(REPO), "rev-parse", "HEAD"]),
        "git_dirty": bool(git_status),
        "git_status_porcelain": git_status,
        "config_path": recorded_config,
        "config_path_resolved": str(resolved_config),
        "tasks_path": recorded_tasks,
        "tasks_path_resolved": str(resolved_tasks),
        "config": {"path": recorded_config, "sha256": file_sha256(resolved_config)},
        "tasks": {"path": recorded_tasks, "sha256": file_sha256(resolved_tasks)},
        "compiler": {"path": compiler_path, "version": compiler_version},
        "compiler_command": compiler,
        "compiler_located_path": compiler_path,
        "compiler_resolved_path": str(resolved_compiler),
        "compiler_sha256": file_sha256(resolved_compiler),
        "compiler_version_output": version_output,
        "compiler_version_first_line": compiler_version,
        "compiler_target": command_output([located_compiler, "-dumpmachine"]),
        "baseline_flags": list(baseline_flags),
        "strict_flags": list(strict_flags),
        "sanitizer_flags": list(sanitizer_flags),
    }


def write_run_metadata(run_dir: Path, metadata: dict) -> Path:
    """Atomically publish metadata once, refusing to replace an existing record."""
    serialized = json.dumps(metadata, ensure_ascii=False, indent=2) + "\n"
    run_dir.mkdir(parents=True, exist_ok=True)
    output_path = run_dir / "metadata.json"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".metadata.json.", dir=run_dir
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(serialized)
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary_path, output_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return output_path
