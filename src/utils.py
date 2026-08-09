"""Shared utilities: repo paths, config/task loading, sys.path bootstrap."""
import json
import sys
from pathlib import Path
from typing import Any

import yaml

# 仓库根目录（src/ 的上一级）
REPO = Path(__file__).resolve().parent.parent

# 确保 src/ 在 sys.path 中，支持从任意目录运行 `python3 src/xxx.py`
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))


def load_config(path: Path) -> dict:
    """Load a YAML config file."""
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_pipeline_config(cfg_path: Path) -> dict:
    """Load pipeline section from the default experiment config."""
    cfg = load_config(cfg_path)
    return cfg["pipeline"]


def load_tasks(path: Path, require_contract: bool = False) -> list[dict[str, Any]]:
    """Load tasks from a JSONL file (one JSON object per line)."""
    from task_schema import validate_tasks

    tasks = []
    source_locations = []
    with open(path, encoding="utf-8") as f:
        for line_number, line in enumerate(f, start=1):
            line = line.strip()
            if line:
                try:
                    tasks.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"invalid JSON in {path} at line {line_number}: {exc.msg}"
                    ) from exc
                source_locations.append(f"{path}:{line_number}")
    validate_tasks(
        tasks, require_contract=require_contract, source_locations=source_locations
    )
    return tasks


def tasks_file_from(pipe: dict, repo: Path = REPO) -> Path:
    """Resolve the tasks file path relative to the repo root."""
    return repo / pipe.get("tasks_file", "data/general_c/tasks.jsonl")
