"""Aggregate results and compute benchmark metrics.

Metrics (plan §4.4):
  Compile@1     = compiled tasks / total tasks
  Functional@1  = tasks passing all tests / total tasks
  TestPassRate  = passed test cases / total test cases

Also records error taxonomy per task:
  compile_error / runtime_error / timeout / wrong_answer / unexpected_output / pass

Default output: results/results.csv, results/summary.json
Quality aggregation output: results/aggregates/<run_id>/
"""
import argparse
import ctypes
import csv
import errno
import hashlib
import json
import os
import re
import stat
import sys
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path

import yaml

from task_schema import validate_tasks
from utils import REPO, load_pipeline_config, load_tasks, tasks_file_from

ERROR_ORDER = ["compile_error", "runtime_error", "timeout", "wrong_answer", "unexpected_output", "pass"]
SAFE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
SAFE_PATH_COMPONENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
SAFE_GIT_PATH_COMPONENT_RE = re.compile(r"[A-Za-z0-9._-]+\Z")
RENAME_EXCL = 0x00000004
RENAME_NOREPLACE = 0x00000001


def load_quality_results(path: Path) -> dict:
    """Load a quality summary and return its rows keyed by safe task ID."""
    try:
        payload = json.loads(path.read_bytes())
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


def _safe_relative_components(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError(f"{label} must be a nonempty relative safe path")
    components = tuple(value.split("/"))
    if any(
        component in ("", ".", "..")
        or not SAFE_PATH_COMPONENT_RE.fullmatch(component)
        for component in components
    ):
        raise ValueError(
            f"{label} must be a relative safe path without empty, dot, dotdot, "
            "or unsafe components"
        )
    return components


def _directory_flags() -> int:
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise RuntimeError("O_NOFOLLOW and O_DIRECTORY are required to pin directories")
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_pinned_directory(path: Path, label: str) -> int:
    try:
        descriptor = os.open(path, _directory_flags())
    except OSError as exc:
        raise OSError(f"cannot pin {label} without following symlinks: {path}: {exc}") from exc
    if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ValueError(f"{label} is not a directory: {path}")
    return descriptor


def _pin_absolute_directory(
    path: Path, cleanup: ExitStack
) -> tuple[int, list[tuple[int, str, int]]]:
    if not path.is_absolute():
        raise ValueError(f"repository root must be absolute: {path}")
    root_fd = _open_pinned_directory(Path("/"), "filesystem root")
    cleanup.callback(os.close, root_fd)
    parent_fd = root_fd
    ancestry = []
    for component in path.parts[1:]:
        if component in ("", ".", ".."):
            raise ValueError(f"repository root contains unsafe component: {component!r}")
        child_fd = _open_child_directory(
            parent_fd, component, "repository ancestry"
        )
        cleanup.callback(os.close, child_fd)
        ancestry.append((parent_fd, component, child_fd))
        parent_fd = child_fd
    return parent_fd, ancestry


def _read_regular_file_at(
    root_fd: int, components: tuple[str, ...], label: str
) -> bytes:
    if not components:
        raise ValueError(f"{label} path must name a file")
    opened = []
    parent_fd = root_fd
    try:
        for component in components[:-1]:
            directory_fd = _open_child_directory(parent_fd, component, label)
            opened.append(directory_fd)
            parent_fd = directory_fd
        descriptor = os.open(
            components[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd
        )
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError(f"{label} must be a regular non-symlink file")
            chunks = []
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            os.close(descriptor)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise OSError(f"cannot read pinned {label}: {exc}") from exc
    finally:
        for descriptor in reversed(opened):
            os.close(descriptor)


def _normalized_git_components(
    value: str, base_components: tuple[str, ...], label: str
) -> tuple[str, ...]:
    if not value or "\\" in value:
        raise ValueError(f"{label} contains an unsafe path")
    components = [] if value.startswith("/") else list(base_components)
    for component in value.split("/"):
        if component in ("", "."):
            continue
        if component == "..":
            if not components:
                raise ValueError(f"{label} escapes filesystem root")
            components.pop()
        elif not SAFE_GIT_PATH_COMPONENT_RE.fullmatch(component):
            raise ValueError(f"{label} contains unsafe component: {component!r}")
        else:
            components.append(component)
    if not components:
        raise ValueError(f"{label} must name a directory")
    return tuple(components)


def _pin_components_from_root(
    root_fd: int,
    components: tuple[str, ...],
    cleanup: ExitStack,
    label: str,
) -> tuple[int, list[tuple[int, str, int]]]:
    parent_fd = root_fd
    ancestry = []
    for component in components:
        child_fd = _open_child_directory(parent_fd, component, label)
        cleanup.callback(os.close, child_fd)
        ancestry.append((parent_fd, component, child_fd))
        parent_fd = child_fd
    return parent_fd, ancestry


def _git_commit_from_pinned_repo(
    repo_fd: int,
    repo_components: tuple[str, ...],
    filesystem_root_fd: int,
    cleanup: ExitStack,
) -> tuple[str, list[tuple[int, str, int]]]:
    git_entry = os.stat(".git", dir_fd=repo_fd, follow_symlinks=False)
    if stat.S_ISDIR(git_entry.st_mode):
        gitdir_fd = _open_child_directory(repo_fd, ".git", "git directory")
        cleanup.callback(os.close, gitdir_fd)
        gitdir_components = (*repo_components, ".git")
        git_ancestry = [(repo_fd, ".git", gitdir_fd)]
    elif stat.S_ISREG(git_entry.st_mode):
        marker = _read_regular_file_at(repo_fd, (".git",), "worktree gitdir marker")
        try:
            marker_text = marker.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise ValueError("worktree .git marker must be UTF-8") from exc
        if not marker_text.startswith("gitdir: "):
            raise ValueError("worktree .git marker must contain a gitdir path")
        gitdir_components = _normalized_git_components(
            marker_text[len("gitdir: "):], repo_components, "worktree gitdir"
        )
        gitdir_fd, git_ancestry = _pin_components_from_root(
            filesystem_root_fd, gitdir_components, cleanup, "worktree gitdir"
        )
    else:
        raise ValueError("repository .git must be a regular file or directory")

    try:
        commondir_bytes = _read_regular_file_at(
            gitdir_fd, ("commondir",), "git common-dir marker"
        )
    except FileNotFoundError:
        common_fd = gitdir_fd
        common_ancestry = []
    else:
        try:
            commondir_text = commondir_bytes.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise ValueError("git common-dir marker must be UTF-8") from exc
        common_components = _normalized_git_components(
            commondir_text, gitdir_components, "git common-dir"
        )
        common_fd, common_ancestry = _pin_components_from_root(
            filesystem_root_fd, common_components, cleanup, "git common-dir"
        )

    git_ancestry = [*git_ancestry, *common_ancestry]
    _validate_pinned_ancestry(git_ancestry)
    head = _read_regular_file_at(gitdir_fd, ("HEAD",), "git HEAD").decode(
        "ascii"
    ).strip()
    if re.fullmatch(r"[0-9a-f]{40}", head):
        commit = head
    elif head.startswith("ref: "):
        reference = head[len("ref: "):]
        reference_components = _safe_relative_components(reference, "git HEAD ref")
        try:
            commit = _read_regular_file_at(
                common_fd, reference_components, "git HEAD ref"
            ).decode("ascii").strip()
        except FileNotFoundError:
            packed = _read_regular_file_at(
                common_fd, ("packed-refs",), "git packed refs"
            ).decode("ascii")
            matches = [
                line.split(" ", 1)[0]
                for line in packed.splitlines()
                if not line.startswith(("#", "^")) and line.endswith(f" {reference}")
            ]
            if len(matches) != 1:
                raise ValueError(f"git HEAD ref is missing or duplicated: {reference}")
            commit = matches[0]
    else:
        raise ValueError(f"git HEAD has unsupported content: {head!r}")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError(f"git HEAD resolves to malformed commit: {commit!r}")
    _validate_pinned_ancestry(git_ancestry)
    return commit, git_ancestry


def _open_child_directory(
    parent_fd: int, name: str, label: str, *, create: bool = False
) -> int:
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
            os.fsync(parent_fd)
        except FileExistsError:
            pass
    try:
        descriptor = os.open(name, _directory_flags(), dir_fd=parent_fd)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise OSError(
            f"cannot pin {label} without following symlinks: {name}: {exc}"
        ) from exc
    if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ValueError(f"{label} must be a non-symlink directory: {name}")
    return descriptor


def _pin_results_directory(
    repo_fd: int,
    components: tuple[str, ...],
    cleanup: ExitStack,
    base_ancestry: list[tuple[int, str, int]],
) -> tuple[int, list[tuple[int, str, int]]]:
    ancestry = list(base_ancestry)
    parent_fd = repo_fd
    for component in components:
        child_fd = _open_child_directory(
            parent_fd, component, "pipeline results_dir", create=True
        )
        cleanup.callback(os.close, child_fd)
        ancestry.append((parent_fd, component, child_fd))
        parent_fd = child_fd
    return parent_fd, ancestry


def _validate_pinned_ancestry(ancestry: list[tuple[int, str, int]]) -> None:
    for parent_fd, name, child_fd in ancestry:
        try:
            visible = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except OSError as exc:
            raise RuntimeError(
                f"aggregate root or directory ancestry changed or disappeared at {name!r}"
            ) from exc
        pinned = os.fstat(child_fd)
        if (
            not stat.S_ISDIR(visible.st_mode)
            or visible.st_dev != pinned.st_dev
            or visible.st_ino != pinned.st_ino
        ):
            raise RuntimeError(
                f"aggregate root or directory ancestry changed or became a symlink at {name!r}"
            )


def _parse_json_object(data: bytes, label: str) -> dict:
    try:
        payload = json.loads(data)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {label}: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} payload must be an object")
    return payload


def _parse_pipeline_config(data: bytes, path: Path) -> dict:
    try:
        config = yaml.safe_load(data)
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(config, dict) or not isinstance(config.get("pipeline"), dict):
        raise ValueError(f"config {path} must contain a pipeline object")
    return config["pipeline"]


def _parse_tasks(data: bytes, path: Path) -> list[dict]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"tasks file is not UTF-8: {path}") from exc
    tasks = []
    locations = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            tasks.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"invalid JSON in {path} at line {line_number}: {exc.msg}"
            ) from exc
        locations.append(f"{path}:{line_number}")
    validate_tasks(tasks, source_locations=locations)
    return tasks


def _require_matching_run_id(payload: dict, requested_run_id: str, label: str) -> None:
    recorded_run_id = payload.get("run_id")
    if recorded_run_id != requested_run_id:
        raise ValueError(
            f"{label} run_id must match requested {requested_run_id!r}; "
            f"found {recorded_run_id!r}"
        )


def _write_bytes_at_exclusive(directory_fd: int, name: str, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(name, flags, 0o600, dir_fd=directory_fd)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError(f"aggregate artifact must be a regular file: {name}")
        offset = 0
        while offset < len(data):
            offset += os.write(descriptor, data[offset:])
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_json_at_exclusive(directory_fd: int, name: str, value: dict) -> None:
    data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _write_bytes_at_exclusive(directory_fd, name, data)


def _write_snapshot_at(
    staging_fd: int, components: tuple[str, ...], data: bytes
) -> None:
    if not isinstance(components, tuple):
        raise ValueError("aggregate snapshot path must be a tuple of safe components")
    validated = _safe_relative_components(
        "/".join(components), "aggregate snapshot path"
    )
    if validated != components or not components:
        raise ValueError("aggregate snapshot path must be a relative safe path")
    opened = []
    parent_fd = staging_fd
    try:
        for component in components[:-1]:
            child_fd = _open_child_directory(
                parent_fd, component, "aggregate snapshot directory", create=True
            )
            opened.append(child_fd)
            parent_fd = child_fd
        _write_bytes_at_exclusive(parent_fd, components[-1], data)
        os.fsync(parent_fd)
    finally:
        for descriptor in reversed(opened):
            os.close(descriptor)


def _write_json_at_atomic(directory_fd: int, name: str, value: dict) -> None:
    temporary_name = f".{name}.{uuid.uuid4().hex}.tmp"
    try:
        _write_json_at_exclusive(directory_fd, temporary_name, value)
        os.rename(
            temporary_name,
            name,
            src_dir_fd=directory_fd,
            dst_dir_fd=directory_fd,
        )
        os.fsync(directory_fd)
    finally:
        try:
            os.unlink(temporary_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass


def _open_quality_run_at(results_fd: int, run_id: str) -> int:
    runs_fd = _open_child_directory(results_fd, "runs", "quality runs directory")
    try:
        try:
            return _open_child_directory(
                runs_fd, validate_run_id(run_id), "quality run directory"
            )
        except OSError as exc:
            raise ValueError(
                "quality run directory escapes configured results/runs or is a symlink"
            ) from exc
    finally:
        os.close(runs_fd)


def _read_run_artifact(directory_fd: int, name: str) -> tuple[dict, str]:
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        descriptor = os.open(name, flags, dir_fd=directory_fd)
    except OSError as exc:
        raise OSError(
            f"required {name} must be a regular non-symlink run artifact: {exc}"
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError(f"required {name} must be a regular non-symlink run artifact")
        chunks = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(descriptor)
    return _parse_json_object(data, name), hashlib.sha256(data).hexdigest()


def is_functional_pass(verdict: str, passed: int, total: int) -> bool:
    """Return whether a task completed all tests with a clean verdict."""
    return verdict == "pass" and passed == total


def summarize_rows(
    rows: list[dict],
    quality_by_task: dict | None = None,
    sanitizer_available: bool = True,
) -> dict:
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
            "sanitizer_available": sanitizer_available,
            "sanitizer_tasks": quality_tasks if sanitizer_available else 0,
            "SanitizerPass@1": round(
                sum(quality_by_task[task_id]["sanitizer_pass"] for task_id in expected_ids) / quality_tasks, 4
            ) if sanitizer_available and quality_tasks else (
                0 if sanitizer_available else None
            ),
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


def _read_baseline_json_at(
    directory_fd: int,
    components: tuple[str, ...],
    display_path: str,
    label: str,
    manifest: list[dict],
) -> dict | None:
    try:
        data = _read_regular_file_at(directory_fd, components, label)
    except FileNotFoundError:
        manifest.append({
            "source_path": display_path,
            "snapshot_path": None,
            "sha256": None,
        })
        return None
    source_components = _safe_relative_components(
        display_path, "baseline input source path"
    )
    snapshot_components = ("inputs", "baseline", *source_components)
    manifest.append({
        "source_path": display_path,
        "snapshot_path": str(Path(*snapshot_components)),
        "sha256": hashlib.sha256(data).hexdigest(),
        "_snapshot_components": snapshot_components,
        "_data": data,
    })
    return _parse_json_object(data, label)


def _collect_rows_pinned(
    tasks: list[dict],
    repo_fd: int,
    results_fd: int,
    generated_components: tuple[str, ...],
    results_components: tuple[str, ...],
) -> tuple[list[dict], list[dict]]:
    rows = []
    manifest = []
    for task in tasks:
        tid = task["id"]
        compile_components = (*generated_components, tid, "compile.json")
        compile_display = str(Path(*compile_components))
        compile_info = _read_baseline_json_at(
            repo_fd,
            compile_components,
            compile_display,
            f"compile result for {tid}",
            manifest,
        )
        if compile_info is None:
            rows.append({
                "id": tid, "category": task.get("category", ""),
                "compile": "0", "functional": "0", "test_pass_rate": "0.0",
                "error_type": "no_generation", "note": "", "passed": 0, "total": 0,
            })
            continue
        if not compile_info.get("compile_success", False):
            note = compile_info.get("error", "").splitlines()
            rows.append({
                "id": tid, "category": task.get("category", ""),
                "compile": "0", "functional": "0", "test_pass_rate": "0.0",
                "error_type": "compile_error", "note": (note[-1] if note else "")[:200],
                "passed": 0, "total": 0,
            })
            continue

        result_name = f"{tid}.json"
        result_display = str(Path(*results_components) / result_name)
        result = _read_baseline_json_at(
            results_fd,
            (result_name,),
            result_display,
            f"functional result for {tid}",
            manifest,
        ) or {}
        verdict = result.get("verdict", "runtime_error")
        passed = result.get("passed", 0)
        total = result.get("total", len(task["tests"]))
        if type(passed) is not int or type(total) is not int:
            raise ValueError(f"baseline result for {tid}: passed and total must be integers")
        if total != len(task["tests"]):
            raise ValueError(
                f"baseline result for {tid}: total test count must equal configured "
                f"test count {len(task['tests'])}; found {total}"
            )
        if passed < 0 or passed > total:
            raise ValueError(
                f"baseline result for {tid}: passed must satisfy 0 <= passed <= total"
            )
        error_type = verdict if verdict in ERROR_ORDER else "runtime_error"
        rows.append({
            "id": tid, "category": task.get("category", ""), "compile": "1",
            "functional": "1" if is_functional_pass(verdict, passed, total) else "0",
            "test_pass_rate": f"{passed / total:.2f}" if total else "0.0",
            "error_type": error_type,
            "note": (result.get("stderr", "").splitlines() or [""])[-1][:200],
            "passed": passed, "total": total,
        })
    return rows, manifest


def _require_metadata_hash(
    metadata: dict, field: str, current_hash: str
) -> None:
    recorded = metadata.get(field)
    if not isinstance(recorded, dict):
        raise ValueError(f"metadata.json {field} must be an object with a sha256 field")
    recorded_hash = recorded.get("sha256")
    if recorded_hash != current_hash:
        raise ValueError(
            f"metadata {field} hash does not match current configured {field} file "
            f"(recorded {recorded_hash!r}, current {current_hash})"
        )


def _validate_sanitizer_metadata(metadata: dict) -> bool:
    sanitizer_supported = metadata.get("sanitizer_supported")
    probe = metadata.get("sanitizer_probe")
    if type(sanitizer_supported) is not bool or not isinstance(probe, dict):
        raise ValueError(
            "metadata sanitizer_supported must be bool and sanitizer_probe must be an object"
        )
    probe_supported = probe.get("supported")
    probe_verdict = probe.get("verdict")
    if type(probe_supported) is not bool:
        raise ValueError("metadata sanitizer probe supported must be bool")
    if sanitizer_supported != probe_supported:
        raise ValueError("metadata sanitizer_supported and sanitizer probe must agree")
    if not isinstance(probe_verdict, str) or not probe_verdict:
        raise ValueError("metadata sanitizer probe verdict must be a nonempty string")
    if sanitizer_supported and probe_verdict != "supported":
        raise ValueError("supported sanitizer probe verdict must be supported")
    if not sanitizer_supported and probe_verdict in ("supported", "pass"):
        raise ValueError(
            "unsupported sanitizer probe verdict must explicitly describe failure"
        )
    return sanitizer_supported


def _validate_quality_rows(
    quality_by_task: dict, sanitizer_available: bool
) -> None:
    for task_id, row in quality_by_task.items():
        warning_free = row.get("warning_free")
        sanitizer_pass = row.get("sanitizer_pass")
        if type(warning_free) is not bool:
            raise ValueError(f"quality data for {task_id}: warning_free must be bool")
        if type(sanitizer_pass) is not bool:
            raise ValueError(f"quality data for {task_id}: sanitizer_pass must be bool")
        strict_verdict = row.get("strict_verdict")
        sanitizer_verdict = row.get("sanitizer_verdict")
        verdict = row.get("verdict")
        findings = row.get("findings")
        for field, value in (
            ("strict_verdict", strict_verdict),
            ("sanitizer_verdict", sanitizer_verdict),
            ("verdict", verdict),
        ):
            if not isinstance(value, str) or not value:
                raise ValueError(f"quality data for {task_id}: {field} must be nonempty text")
        contains_no_generation = "no_generation" in (
            strict_verdict, sanitizer_verdict, verdict
        ) or (
            isinstance(findings, list) and "no_generation" in findings
        )
        if contains_no_generation:
            expected_no_generation = {
                "warning_free": False,
                "sanitizer_pass": False,
                "strict_verdict": "no_generation",
                "sanitizer_verdict": "no_generation",
                "verdict": "no_generation",
                "findings": ["no_generation"],
            }
            if any(row.get(field) != value for field, value in expected_no_generation.items()):
                raise ValueError(
                    f"quality data for {task_id}: no_generation row is internally inconsistent"
                )
            continue
        if warning_free != (strict_verdict == "pass"):
            raise ValueError(
                f"quality data for {task_id}: warning_free contradicts strict_verdict"
            )
        if sanitizer_pass != (sanitizer_verdict == "pass"):
            raise ValueError(
                f"quality data for {task_id}: sanitizer_pass contradicts sanitizer_verdict"
            )
        if not sanitizer_available and sanitizer_verdict != "sanitizer_unsupported":
            raise ValueError(
                f"quality data for {task_id}: sanitizer unavailable requires "
                "sanitizer_unsupported verdict"
            )
        if sanitizer_available and sanitizer_verdict == "sanitizer_unsupported":
            raise ValueError(
                f"quality data for {task_id}: sanitizer_unsupported contradicts "
                "available sanitizer"
            )
        expected_verdict = strict_verdict if strict_verdict != "pass" else sanitizer_verdict
        expected_findings = [
            item for item in (strict_verdict, sanitizer_verdict) if item != "pass"
        ]
        if verdict != expected_verdict:
            raise ValueError(f"quality data for {task_id}: verdict is internally inconsistent")
        if findings != expected_findings:
            raise ValueError(f"quality data for {task_id}: findings are internally inconsistent")


def _require_quality_coverage(tasks: list[dict], quality_by_task: dict) -> None:
    expected_ids = {task["id"] for task in tasks}
    quality_ids = set(quality_by_task)
    missing = expected_ids - quality_ids
    unknown = quality_ids - expected_ids
    if missing or unknown:
        details = []
        if missing:
            details.append(f"missing IDs: {', '.join(sorted(missing))}")
        if unknown:
            details.append(f"unknown IDs: {', '.join(sorted(unknown))}")
        raise ValueError(f"quality coverage mismatch ({'; '.join(details)})")


def _entry_exists_at(directory_fd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


def _noreplace_rename_api(platform: str) -> tuple[str, int]:
    if platform == "darwin":
        return "renameatx_np", RENAME_EXCL
    if platform.startswith("linux"):
        return "renameat2", RENAME_NOREPLACE
    raise RuntimeError(
        f"atomic no-replace aggregate publication is unsupported on {platform}"
    )


def _rename_directory_noreplace(
    root_fd: int, source: str, destination: str
) -> None:
    """Atomically rename a directory without replacing an existing destination."""
    symbol, no_replace_flag = _noreplace_rename_api(sys.platform)
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename_noreplace = getattr(libc, symbol)
    except AttributeError as exc:
        raise RuntimeError(
            f"atomic no-replace aggregate publication is unavailable: {symbol}"
        ) from exc
    rename_noreplace.argtypes = (
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    )
    rename_noreplace.restype = ctypes.c_int
    ctypes.set_errno(0)
    result = rename_noreplace(
        root_fd,
        os.fsencode(source),
        root_fd,
        os.fsencode(destination),
        no_replace_flag,
    )
    if result == 0:
        return
    error_number = ctypes.get_errno()
    if error_number in (errno.EEXIST, errno.ENOTEMPTY):
        raise FileExistsError(
            error_number,
            f"aggregate destination already exists: {destination}",
            destination,
        )
    raise OSError(error_number, os.strerror(error_number), destination)


def _require_directory_entry_identity(
    root_fd: int, name: str, pinned_fd: int, label: str
) -> None:
    try:
        visible = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
    except OSError as exc:
        raise RuntimeError(f"{label} changed or disappeared: {name}") from exc
    pinned = os.fstat(pinned_fd)
    if (
        not stat.S_ISDIR(visible.st_mode)
        or not stat.S_ISDIR(pinned.st_mode)
        or visible.st_dev != pinned.st_dev
        or visible.st_ino != pinned.st_ino
    ):
        raise RuntimeError(f"{label} identity changed or was replaced: {name}")


def _require_same_directory_identity(
    first_fd: int, second_fd: int, label: str
) -> None:
    first = os.fstat(first_fd)
    second = os.fstat(second_fd)
    if (
        not stat.S_ISDIR(first.st_mode)
        or not stat.S_ISDIR(second.st_mode)
        or first.st_dev != second.st_dev
        or first.st_ino != second.st_ino
    ):
        raise RuntimeError(f"{label} file descriptors identify different directories")


def _clean_directory_contents(directory_fd: int) -> None:
    for name in os.listdir(directory_fd):
        item = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if stat.S_ISDIR(item.st_mode):
            child_fd = _open_child_directory(
                directory_fd, name, "aggregate staging cleanup"
            )
            try:
                _clean_directory_contents(child_fd)
            finally:
                os.close(child_fd)
            os.rmdir(name, dir_fd=directory_fd)
        else:
            os.unlink(name, dir_fd=directory_fd)


def _clean_staging_at(
    root_fd: int, staging_fd: int, staging_name: str
) -> None:
    try:
        _clean_directory_contents(staging_fd)
        os.fsync(staging_fd)
    finally:
        try:
            os.rmdir(staging_name, dir_fd=root_fd)
        except FileNotFoundError:
            pass


def _publish_aggregate(
    results_dir: Path,
    results_fd: int,
    ancestry: list[tuple[int, str, int]],
    run_id: str,
    summary: dict,
    provenance: dict,
    baseline_snapshots: list[dict],
) -> Path:
    aggregates_dir = results_dir / "aggregates"
    validated_run_id = validate_run_id(run_id)
    root_flags = _directory_flags()
    root_fd = _open_child_directory(
        results_fd, "aggregates", "aggregate root", create=True
    )
    publication_ancestry = [*ancestry, (results_fd, "aggregates", root_fd)]
    lock_name = f".{validated_run_id}.lock"
    lock_fd = None
    staging_fd = None
    staging_name = None
    published = False
    try:
        lock_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        try:
            lock_fd = os.open(lock_name, lock_flags, 0o600, dir_fd=root_fd)
        except FileExistsError as exc:
            raise FileExistsError(
                f"aggregate publication lock already exists; run may be in progress: {lock_name}"
            ) from exc
        os.fsync(lock_fd)
        if _entry_exists_at(root_fd, validated_run_id):
            raise FileExistsError(
                f"aggregate already exists: {aggregates_dir / validated_run_id}"
            )

        staging_name = f".{validated_run_id}.staging-{uuid.uuid4().hex}"
        os.mkdir(staging_name, mode=0o700, dir_fd=root_fd)
        try:
            staging_fd = os.open(staging_name, root_flags, dir_fd=root_fd)
        except Exception:
            os.rmdir(staging_name, dir_fd=root_fd)
            raise
        try:
            _write_json_at_atomic(
                staging_fd,
                "status.json",
                {"run_id": run_id, "status": "running"},
            )
            _write_json_at_atomic(staging_fd, "summary.json", summary)
            for snapshot in baseline_snapshots:
                _write_snapshot_at(
                    staging_fd,
                    snapshot["_snapshot_components"],
                    snapshot["_data"],
                )
            _write_json_at_atomic(staging_fd, "provenance.json", provenance)
            _write_json_at_atomic(
                staging_fd,
                "status.json",
                {
                    "run_id": run_id,
                    "status": "complete",
                    "tasks": summary["total_tasks"],
                },
            )
            if _entry_exists_at(root_fd, validated_run_id):
                raise FileExistsError(
                    f"aggregate already exists: {aggregates_dir / validated_run_id}"
                )
            _require_directory_entry_identity(
                root_fd, staging_name, staging_fd, "aggregate staging pathname"
            )
            _rename_directory_noreplace(root_fd, staging_name, validated_run_id)
            final_fd = None
            try:
                final_fd = _open_child_directory(
                    root_fd, validated_run_id, "published aggregate directory"
                )
                _require_same_directory_identity(
                    final_fd,
                    staging_fd,
                    "published aggregate staging identity",
                )
                _require_directory_entry_identity(
                    root_fd,
                    validated_run_id,
                    final_fd,
                    "published aggregate pathname identity",
                )
            except Exception as identity_error:
                if final_fd is not None:
                    os.close(final_fd)
                    final_fd = None
                rejected_name = (
                    f".{validated_run_id}.rejected-{uuid.uuid4().hex}"
                )
                try:
                    _rename_directory_noreplace(
                        root_fd, validated_run_id, rejected_name
                    )
                    os.fsync(root_fd)
                except Exception as quarantine_error:
                    raise RuntimeError(
                        "published aggregate staging identity mismatch; "
                        f"failed to quarantine concurrent replacement: {quarantine_error}"
                    ) from identity_error
                raise RuntimeError(
                    "published aggregate staging identity changed or was replaced; "
                    f"concurrent directory preserved as {rejected_name}"
                ) from identity_error
            finally:
                if final_fd is not None:
                    os.close(final_fd)
            published = True
            os.fsync(root_fd)
            _validate_pinned_ancestry(publication_ancestry)
        except Exception as exc:
            try:
                _write_json_at_atomic(
                    staging_fd,
                    "status.json",
                    {"run_id": run_id, "status": "failed", "error": str(exc)[:1000]},
                )
            except Exception:
                if not published:
                    _clean_staging_at(root_fd, staging_fd, staging_name)
            raise
    finally:
        if staging_fd is not None:
            os.close(staging_fd)
        if lock_fd is not None:
            os.close(lock_fd)
            try:
                os.unlink(lock_name, dir_fd=root_fd)
                os.fsync(root_fd)
            except FileNotFoundError:
                pass
        os.close(root_fd)

    return aggregates_dir / validated_run_id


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


def _run_quality_with_repo(
    run_id: str,
    repo_fd: int,
    cleanup: ExitStack,
    repo_ancestry: list[tuple[int, str, int]],
) -> int:
    config_components = ("configs", "qwen25coder7b.yaml")
    config_display = str(Path(*config_components))
    config_bytes = _read_regular_file_at(
        repo_fd, config_components, "pipeline config"
    )
    config_hash = hashlib.sha256(config_bytes).hexdigest()
    pipe = _parse_pipeline_config(config_bytes, Path(config_display))
    tasks_components = _safe_relative_components(
        pipe.get("tasks_file", "data/general_c/tasks.jsonl"),
        "pipeline tasks_file",
    )
    tasks_display = str(Path(*tasks_components))
    tasks_bytes = _read_regular_file_at(repo_fd, tasks_components, "tasks file")
    tasks_hash = hashlib.sha256(tasks_bytes).hexdigest()
    tasks = _parse_tasks(tasks_bytes, Path(tasks_display))
    generated_components = _safe_relative_components(
        pipe.get("generated_dir"), "pipeline generated_dir"
    )
    results_components = _safe_relative_components(
        pipe.get("results_dir"), "pipeline results_dir"
    )
    results_dir = REPO.joinpath(*results_components)
    results_fd, ancestry = _pin_results_directory(
        repo_fd, results_components, cleanup, repo_ancestry
    )
    directory_fd = _open_quality_run_at(results_fd, run_id)
    source_artifacts = {}
    artifacts = {}
    try:
        for name in ("status.json", "metadata.json", "quality_summary.json"):
            payload, digest = _read_run_artifact(directory_fd, name)
            artifacts[name] = payload
            source_artifacts[name] = {
                "path": str(Path(*results_components) / "runs" / run_id / name),
                "sha256": digest,
            }
    finally:
        os.close(directory_fd)

    status = artifacts["status.json"]
    _require_matching_run_id(status, run_id, "status.json")
    if status.get("status") != "complete":
        raise ValueError(
            f"status.json status must be complete; found {status.get('status')!r}"
        )

    metadata = artifacts["metadata.json"]
    _require_matching_run_id(metadata, run_id, "metadata.json")
    _require_metadata_hash(metadata, "config", config_hash)
    _require_metadata_hash(metadata, "tasks", tasks_hash)
    sanitizer_available = _validate_sanitizer_metadata(metadata)

    quality_payload = artifacts["quality_summary.json"]
    _require_matching_run_id(quality_payload, run_id, "quality_summary.json")
    quality_by_task = _quality_results_from_payload(quality_payload)
    _require_quality_coverage(tasks, quality_by_task)
    status_tasks = status.get("tasks")
    if type(status_tasks) is not int or status_tasks != len(quality_by_task) or status_tasks != len(tasks):
        raise ValueError(
            "status.json tasks must equal quality row count and current task count "
            f"({len(quality_by_task)} and {len(tasks)}); found {status_tasks!r}"
    )
    _validate_quality_rows(quality_by_task, sanitizer_available)
    rows, baseline_inputs = _collect_rows_pinned(
        tasks,
        repo_fd,
        results_fd,
        generated_components,
        results_components,
    )
    summary = summarize_rows(
        rows, quality_by_task, sanitizer_available=sanitizer_available
    )
    aggregate_git_commit, git_ancestry = _git_commit_from_pinned_repo(
        repo_fd, tuple(REPO.parts[1:]), repo_ancestry[0][0], cleanup
    )
    ancestry.extend(git_ancestry)
    baseline_provenance = [
        {
            "source_path": item["source_path"],
            "snapshot_path": item["snapshot_path"],
            "sha256": item["sha256"],
        }
        for item in baseline_inputs
    ]
    baseline_snapshots = [item for item in baseline_inputs if item["sha256"] is not None]
    provenance = {
        "source_quality_run": {
            "run_id": run_id,
            "path": str(Path(*results_components) / "runs" / run_id),
        },
        "aggregate_git_commit": aggregate_git_commit,
        "config": {"path": config_display, "sha256": config_hash},
        "tasks": {"path": tasks_display, "sha256": tasks_hash},
        "baseline_inputs": baseline_provenance,
        "source_artifacts": source_artifacts,
    }
    aggregate_dir = _publish_aggregate(
        results_dir,
        results_fd,
        ancestry,
        run_id,
        summary,
        provenance,
        baseline_snapshots,
    )
    summary_path = aggregate_dir / "summary.json"

    print(f"Compile@1      = {summary['Compile@1']:.4f}")
    print(f"Functional@1   = {summary['Functional@1']:.4f}")
    print(f"TestPassRate   = {summary['TestPassRate']:.4f}")
    print(f"WarningFree@1  = {summary['WarningFree@1']:.4f}")
    sanitizer_display = (
        f"{summary['SanitizerPass@1']:.4f}"
        if summary["SanitizerPass@1"] is not None
        else "unavailable"
    )
    print(f"SanitizerPass@1 = {sanitizer_display}")
    print(f"-> {summary_path}")
    return 0


def _run_quality(run_id: str) -> int:
    with ExitStack() as cleanup:
        repo_fd, repo_ancestry = _pin_absolute_directory(REPO, cleanup)
        _validate_pinned_ancestry(repo_ancestry)
        return _run_quality_with_repo(
            run_id, repo_fd, cleanup, repo_ancestry
        )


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
