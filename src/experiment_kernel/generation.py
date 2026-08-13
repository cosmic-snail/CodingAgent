"""Pure, device-neutral generation requests and candidate adaptation."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .artifacts import ArtifactRef
from .canonical import canonical_digest
from .contracts import Candidate, SchemaError, TaskSpec, _digest, _frozen_json, _plain_json, _reject_nonportable_data, _sampling, _text


@dataclass(frozen=True)
class GeneratedCandidate:
    """A candidate paired with the content-addressed raw provider response."""
    candidate: Candidate
    raw_response: ArtifactRef


class GenerationExtractionError(SchemaError):
    """Response extraction failed after its raw bytes were safely retained."""
    def __init__(self, message: str, raw_response: ArtifactRef):
        super().__init__(message)
        self.raw_response = raw_response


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


def _portable_plan_text(value: Any, field: str) -> str:
    value = _text(value, field)
    _reject_nonportable_data(value, field)
    if value.startswith(("/", "\\")) or "\\" in value or "://" in value:
        raise SchemaError(f"{field} must not be a deployment path or endpoint")
    return value


def _task_prompt_data(task: TaskSpec) -> Mapping[str, Any]:
    spec = _plain_json(task.specification)
    payload = spec.get("domain_payload") if isinstance(spec, dict) else None
    legacy = payload.get("legacy_task") if isinstance(payload, dict) else None
    return legacy if isinstance(legacy, Mapping) else spec


def build_generation_request(task: TaskSpec, plan: Mapping[str, Any], seed: Any, *, checkpoint_digest: str | None = None, task_release: str | None = None, split: str | None = None, require_held_out: bool = False) -> dict[str, Any]:
    """Return the entire portable provider request, with exactly five fields."""
    if not isinstance(task, TaskSpec):
        raise SchemaError("task must be a TaskSpec")
    _reject_nonportable_data(task.to_dict(), "task")
    model = _portable_plan_text(_plan_value(plan, "model"), "model")
    sampling = dict(_sampling(_plan_value(plan, "sampling")))
    if "n" in sampling and sampling["n"] != 1:
        raise SchemaError("generation sampling n must be exactly 1")
    sampling["n"] = 1
    system_prompt = _portable_plan_text(_plan_value(plan, "system_prompt"), "system_prompt")
    if "task_revision" in plan:
        _portable_plan_text(plan["task_revision"], "task_revision")
    _frozen_json(seed, "seed")
    _reject_nonportable_data(seed, "seed")
    messages = build_messages(system_prompt, _task_prompt_data(task))
    if checkpoint_digest is not None: _digest(checkpoint_digest, "checkpoint_digest")
    if (task_release is None) != (split is None): raise SchemaError("task_release and split must be paired")
    if task_release is not None and (not isinstance(task_release, str) or not task_release or not isinstance(split, str) or not split or split in {"train", "development"}):
        raise SchemaError("task_release and split must be safe held-out provenance")
    if require_held_out and (split is None or split in {"train", "development"}): raise SchemaError("checkpoint generation requires held-out split")
    return {"task": task.to_dict(), "messages": messages, "model": model, "sampling": sampling, "seed": seed, "checkpoint_digest": checkpoint_digest, "task_release": task_release, "split": split}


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


def generate_candidates(target: Any, task: TaskSpec, plan: Mapping[str, Any], seeds: Sequence[Any], *, store: Any = None, checkpoint_digest: str | None = None, task_release: str | None = None, split: str | None = None, require_held_out: bool = False) -> tuple[Candidate | GeneratedCandidate, ...]:
    """Issue exactly one n=1 request for every fixed seed and create candidates."""
    if not isinstance(seeds, (tuple, list)):
        raise SchemaError("seeds must be a sequence")
    # Validate the whole batch before contacting a provider.
    requests = tuple(build_generation_request(task, plan, seed, checkpoint_digest=checkpoint_digest, task_release=task_release, split=split, require_held_out=require_held_out) for seed in seeds)
    candidates = []
    for seed, request in zip(seeds, requests):
        raw_response = target.generate(request)
        # Raw bytes are made before extraction and are the bytes used by Candidate.create.
        raw = _raw_bytes(raw_response)
        raw_ref = store.put_bytes(raw, "application/json") if store is not None else None
        try:
            from extract_code import extract_c_code
            source = extract_c_code(extract_response_text(raw_response)).encode("utf-8")
        except SchemaError as exc:
            if raw_ref is not None:
                raise GenerationExtractionError(str(exc), raw_ref) from exc
            raise
        candidate = Candidate.create(
            task.task_id, str(plan.get("task_revision", "v1")), request["model"],
            canonical_digest(request["messages"]), request["sampling"], seed, raw, {"code.c": source},
        )
        candidates.append(GeneratedCandidate(candidate, raw_ref) if raw_ref is not None else candidate)
    return tuple(candidates)
