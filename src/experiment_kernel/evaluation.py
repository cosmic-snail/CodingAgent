"""Pure evaluator request construction and trusted evidence adaptation."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .canonical import canonical_digest
from .contracts import Candidate, ExecutionEvidence, InfrastructureError, SchemaError, StageResult, StageStatus, _digest, _plain_json


def _identity_mapping(value: Any, field: str) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise SchemaError(f"{field} must be an identity mapping")
    result = dict(value)
    for key, digest in result.items():
        if not isinstance(key, str):
            raise SchemaError(f"{field} keys must be strings")
        _digest(digest, f"{field}.{key}")
    return result


def build_evaluation_request(candidate: Candidate, oracle_bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Build an evaluator request containing only candidate artifact and oracle identities."""
    if not isinstance(candidate, Candidate) or not isinstance(oracle_bundle, Mapping):
        raise SchemaError("candidate and oracle_bundle are required")
    artifacts = _identity_mapping(candidate.content_identities, "artifacts")
    oracles = _identity_mapping(oracle_bundle.get("oracles", {k: v for k, v in oracle_bundle.items() if k not in {"limits", "limit"}}), "oracles")
    limits_value = oracle_bundle.get("limits", oracle_bundle.get("limit"))
    if isinstance(limits_value, str):
        limits = {"default": limits_value}
    else:
        limits = _identity_mapping(limits_value, "limits")
    base = {"candidate_id": candidate.candidate_id, "artifacts": artifacts, "oracles": oracles, "limits": limits}
    return {**base, "request_digest": canonical_digest(base)}


def _infrastructure_evidence(candidate: Candidate, error: Exception) -> ExecutionEvidence:
    return ExecutionEvidence(1, candidate.candidate_id, (StageResult(1, "transport", StageStatus.INFRASTRUCTURE_ERROR, str(error)),))


def evaluate_candidate(target: Any, candidate: Candidate, oracle_bundle: Mapping[str, Any]) -> ExecutionEvidence:
    """Evaluate through a target; transport failures are explicitly non-candidate failures."""
    request = build_evaluation_request(candidate, oracle_bundle)
    try:
        response = target.evaluate(request)
    except (TimeoutError, InfrastructureError, OSError, ConnectionError) as exc:
        return _infrastructure_evidence(candidate, exc)
    except Exception as exc:  # A target boundary must never turn provider failure into model failure.
        return _infrastructure_evidence(candidate, exc)
    if isinstance(response, ExecutionEvidence):
        raise SchemaError("evaluation response must include request_digest")
    if not isinstance(response, Mapping) or set(response) != {"request_digest", "candidate_id", "stages"}:
        raise SchemaError("evaluation response has invalid fields")
    if response["request_digest"] != request["request_digest"]:
        raise SchemaError("evaluation response request_digest does not match request")
    if response["candidate_id"] != candidate.candidate_id:
        raise SchemaError("evaluation response candidate_id does not match candidate")
    try:
        stages = tuple(StageResult.from_dict(stage) for stage in response["stages"])
    except (TypeError, KeyError) as exc:
        raise SchemaError("evaluation response stages are invalid") from exc
    return ExecutionEvidence(1, candidate.candidate_id, stages)
