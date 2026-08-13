"""Pure, device-neutral generation requests and candidate adaptation."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from .canonical import canonical_digest
from .contracts import Candidate, SchemaError, TaskSpec, _plain_json


def build_messages(system_prompt: str, task: Mapping[str, Any]) -> list[dict[str, str]]:
    """Build the legacy C chat prompt without depending on CLI or filesystem state."""
    try:
        user_prompt = (
            f"Task description:\n{task['description']}\n\n"
            f"Function signature to implement:\n{task['signature']}\n"
        )
    except (KeyError, TypeError) as exc:
        raise SchemaError("task must contain description and signature") from exc
    if not isinstance(system_prompt, str) or not system_prompt:
        raise SchemaError("system_prompt must be a non-empty string")
    return [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]


def _plan_value(plan: Mapping[str, Any], field: str) -> Any:
    if not isinstance(plan, Mapping) or field not in plan:
        raise SchemaError(f"generation plan requires {field}")
    return plan[field]


def _task_prompt_data(task: TaskSpec) -> Mapping[str, Any]:
    spec = _plain_json(task.specification)
    payload = spec.get("domain_payload") if isinstance(spec, dict) else None
    legacy = payload.get("legacy_task") if isinstance(payload, dict) else None
    return legacy if isinstance(legacy, Mapping) else spec


def build_generation_request(task: TaskSpec, plan: Mapping[str, Any], seed: Any) -> dict[str, Any]:
    """Return the entire portable provider request, with exactly five fields."""
    if not isinstance(task, TaskSpec):
        raise SchemaError("task must be a TaskSpec")
    model = _plan_value(plan, "model")
    sampling = dict(_plan_value(plan, "sampling"))
    sampling["n"] = 1
    messages = build_messages(_plan_value(plan, "system_prompt"), _task_prompt_data(task))
    return {"task": task.to_dict(), "messages": messages, "model": model, "sampling": sampling, "seed": seed}


def extract_response_text(raw_response: Any) -> str:
    """Extract the first chat-completion message from a decoded provider response."""
    if isinstance(raw_response, str):
        return raw_response
    try:
        content = raw_response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise SchemaError("generation response has no first choice message content") from exc
    if not isinstance(content, str):
        raise SchemaError("generation response content must be a string")
    return content


def _raw_bytes(raw_response: Any) -> bytes:
    if isinstance(raw_response, bytes):
        return raw_response
    if isinstance(raw_response, str):
        return raw_response.encode("utf-8")
    try:
        return json.dumps(raw_response, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SchemaError("generation response must be JSON serializable") from exc


def generate_candidates(target: Any, task: TaskSpec, plan: Mapping[str, Any], seeds: Sequence[Any]) -> tuple[Candidate, ...]:
    """Issue exactly one n=1 request for every fixed seed and create candidates."""
    if not isinstance(seeds, (tuple, list)):
        raise SchemaError("seeds must be a sequence")
    candidates = []
    for seed in seeds:
        request = build_generation_request(task, plan, seed)
        raw_response = target.generate(request)
        # Raw bytes are made before extraction and are the bytes used by Candidate.create.
        raw = _raw_bytes(raw_response)
        from extract_code import extract_c_code
        source = extract_c_code(extract_response_text(raw_response)).encode("utf-8")
        candidates.append(Candidate.create(
            task.task_id, str(plan.get("task_revision", "v1")), request["model"],
            canonical_digest(request["messages"]), request["sampling"], seed, raw, {"code.c": source},
        ))
    return tuple(candidates)
