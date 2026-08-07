"""Batch code generation via vLLM OpenAI-compatible API.

Usage:
    python src/generate.py [--config configs/qwen25coder7b.yaml]
                           [--task c001_max_of] [--limit N] [--force]

Outputs per task: generated/<task_id>/prompt.txt, raw.json, output.txt
Plus a summary:   generated/generation_summary.jsonl
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests
import yaml

from extract_code import extract_c_code

REPO = Path(__file__).resolve().parent.parent


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_tasks(path: Path) -> list[dict]:
    tasks = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                tasks.append(json.loads(line))
    return tasks


def build_messages(system_prompt: str, task: dict) -> list[dict]:
    user_prompt = (
        f"Task description:\n{task['description']}\n\n"
        f"Function signature to implement:\n{task['signature']}\n"
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def generate_one(cfg: dict, task: dict, system_prompt: str) -> dict:
    api = cfg["api"]
    sampling = cfg["sampling"]
    url = api["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg["model"]["name"],
        "messages": build_messages(system_prompt, task),
        "temperature": sampling["temperature"],
        "top_p": sampling["top_p"],
        "max_tokens": sampling["max_tokens"],
        "n": sampling.get("n", 1),
    }
    headers = {"Authorization": f"Bearer {api.get('api_key', 'EMPTY')}"}
    # 禁用系统/环境代理（macOS 系统代理会导致请求被错误转发）
    session = requests.Session()
    session.trust_env = False
    resp = session.post(url, json=payload, headers=headers,
                        timeout=api.get("timeout_seconds", 300))
    resp.raise_for_status()
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    return {
        "task_id": task["id"],
        "raw_response": data,
        "output_text": content,
        "code": extract_c_code(content),
        "usage": data.get("usage", {}),
        "latency_s": None,  # filled by caller if measured
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate C code for benchmark tasks")
    ap.add_argument("--config", default=str(REPO / "configs" / "qwen25coder7b.yaml"))
    ap.add_argument("--task", action="append", help="only generate these task ids (repeatable)")
    ap.add_argument("--limit", type=int, help="only first N tasks")
    ap.add_argument("--force", action="store_true", help="regenerate even if output exists")
    args = ap.parse_args()

    cfg = load_config(Path(args.config))
    pipe = cfg["pipeline"]
    tasks_file = REPO / pipe.get("tasks_file", "data/general_c/tasks.jsonl")
    tasks = load_tasks(tasks_file)
    if args.task:
        tasks = [t for t in tasks if t["id"] in args.task]
    if args.limit:
        tasks = tasks[: args.limit]

    with open(REPO / pipe["prompt_dir"] / "code_task_system.txt", encoding="utf-8") as f:
        system_prompt = f.read()

    gen_dir = REPO / pipe["generated_dir"]
    gen_dir.mkdir(parents=True, exist_ok=True)
    summary_path = gen_dir / "generation_summary.jsonl"
    summary_f = open(summary_path, "a", encoding="utf-8")

    print(f"[generate] {len(tasks)} task(s) -> {gen_dir}")
    for i, task in enumerate(tasks, 1):
        out_dir = gen_dir / task["id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        code_path = out_dir / "output.txt"
        if code_path.exists() and not args.force:
            print(f"[skip] {task['id']} already generated")
            continue

        t0 = time.time()
        try:
            result = generate_one(cfg, task, system_prompt)
        except Exception as e:  # noqa: BLE001 - record and continue
            print(f"[ERROR] {task['id']}: {e}")
            summary_f.write(json.dumps({
                "task_id": task["id"], "status": "error", "error": str(e),
            }, ensure_ascii=False) + "\n")
            summary_f.flush()
            continue
        latency = time.time() - t0

        (out_dir / "prompt.txt").write_text(
            json.dumps(build_messages(system_prompt, task), ensure_ascii=False, indent=2),
            encoding="utf-8")
        (out_dir / "raw.json").write_text(
            json.dumps(result["raw_response"], ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "output.txt").write_text(result["output_text"], encoding="utf-8")
        (out_dir / "code.c").write_text(result["code"], encoding="utf-8")

        summary_f.write(json.dumps({
            "task_id": task["id"], "status": "ok",
            "usage": result["usage"], "latency_s": round(latency, 2),
            "code_len": len(result["code"]),
        }, ensure_ascii=False) + "\n")
        summary_f.flush()
        print(f"[ok] {task['id']} ({latency:.1f}s, {result['usage'].get('completion_tokens', 0)} tokens)")

    summary_f.close()
    print(f"[done] summary -> {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
