"""Create and persist reproducible experiment run metadata."""
import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from utils import REPO


def make_run_id(now: Optional[datetime] = None) -> str:
    """Return a UTC, filesystem-safe identifier; naive datetimes are rejected."""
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
        command, check=True, capture_output=True, text=True
    ).stdout.strip()


def collect_run_metadata(
    run_id: str,
    config_path: Path,
    tasks_path: Path,
    compiler: str,
    baseline_flags: list[str],
    strict_flags: list[str],
    sanitizer_flags: list[str],
) -> dict:
    """Collect the versioned inputs and toolchain used for one experiment run."""
    compiler_path = shutil.which(compiler) or compiler
    compiler_version = command_output([compiler_path, "--version"]).splitlines()[0]
    return {
        "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "git_commit": command_output(["git", "-C", str(REPO), "rev-parse", "HEAD"]),
        "config": {"path": str(config_path), "sha256": file_sha256(config_path)},
        "tasks": {"path": str(tasks_path), "sha256": file_sha256(tasks_path)},
        "compiler": {"path": str(Path(compiler_path).resolve()), "version": compiler_version},
        "baseline_flags": list(baseline_flags),
        "strict_flags": list(strict_flags),
        "sanitizer_flags": list(sanitizer_flags),
    }


def write_run_metadata(run_dir: Path, metadata: dict) -> Path:
    """Write metadata once, refusing to replace any existing record."""
    run_dir.mkdir(parents=True, exist_ok=True)
    output_path = run_dir / "metadata.json"
    with output_path.open("x", encoding="utf-8") as output:
        json.dump(metadata, output, ensure_ascii=False, indent=2)
        output.write("\n")
    return output_path
