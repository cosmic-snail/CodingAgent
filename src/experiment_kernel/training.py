"""Portable training contracts, deterministic rewards, and held-out checkpoint plans.

This module defines only protocol translation.  It intentionally has no trainer
framework imports and does not turn a portable experiment declaration into a
runtime target until training has been explicitly enabled.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Optional, Protocol, Tuple, runtime_checkable

from .canonical import canonical_digest
from .contracts import CheckpointArtifact, SchemaError, SignalVector, _digest, _frozen_json, _identifier, _plain_json, _profile_id, _strict, _version


def _number(value: Any, field: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise SchemaError("%s must be a number" % field)
    return float(value)


@dataclass(frozen=True)
class RewardRecord:
    """A reproducible reward result, retaining the exact immutable signal input."""
    schema_version: int
    policy_digest: str
    input_signal_identity: str
    input_signal_value: Mapping[str, Any]
    gated_in: bool
    score: float
    FIELDS: ClassVar[Tuple[str, ...]] = ("schema_version", "policy_digest", "input_signal_identity", "input_signal_value", "gated_in", "score")

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "policy_digest", _digest(self.policy_digest, "policy_digest"))
        object.__setattr__(self, "input_signal_identity", _digest(self.input_signal_identity, "input_signal_identity"))
        if not isinstance(self.gated_in, bool):
            raise SchemaError("gated_in must be a boolean")
        object.__setattr__(self, "score", _number(self.score, "score"))
        object.__setattr__(self, "input_signal_value", _frozen_json(self.input_signal_value, "input_signal_value"))
        if self.input_signal_identity != canonical_digest(_plain_json(self.input_signal_value)):
            raise SchemaError("input_signal_identity does not match input_signal_value")

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version, "policy_digest": self.policy_digest,
                "input_signal_identity": self.input_signal_identity,
                "input_signal_value": _plain_json(self.input_signal_value),
                "gated_in": self.gated_in, "score": self.score}

    @classmethod
    def from_dict(cls, data: Any) -> "RewardRecord":
        data = _strict(data, cls.FIELDS, "RewardRecord")
        return cls(**data)


@dataclass(frozen=True)
class FunctionalGatePolicy:
    """Score named numeric signals only when one functional signal is true."""
    schema_version: int
    version: str
    functional_signal: str
    weights: Mapping[str, float]
    digest: str = field(init=False)
    FIELDS: ClassVar[Tuple[str, ...]] = ("schema_version", "version", "functional_signal", "weights", "digest")

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "version", _profile_id(self.version, "version"))
        if not isinstance(self.functional_signal, str) or not self.functional_signal:
            raise SchemaError("functional_signal must be a non-empty string")
        if not isinstance(self.weights, Mapping) or not self.weights:
            raise SchemaError("weights must be a non-empty mapping")
        weights = {name: _number(value, "weights.%s" % name) for name, value in self.weights.items()
                   if isinstance(name, str) and name}
        if len(weights) != len(self.weights):
            raise SchemaError("weight names must be non-empty strings")
        object.__setattr__(self, "weights", _frozen_json(weights, "weights"))
        object.__setattr__(self, "digest", canonical_digest(self.to_dict(include_digest=False)))

    def to_dict(self, *, include_digest: bool = True) -> dict[str, Any]:
        result = {"schema_version": self.schema_version, "version": self.version,
                  "functional_signal": self.functional_signal, "weights": _plain_json(self.weights)}
        if include_digest:
            result["digest"] = self.digest
        return result

    @classmethod
    def from_dict(cls, data: Any) -> "FunctionalGatePolicy":
        data = _strict(data, cls.FIELDS, "FunctionalGatePolicy")
        policy = cls(data["schema_version"], data["version"], data["functional_signal"], data["weights"])
        if data["digest"] != policy.digest:
            raise SchemaError("reward policy digest does not match policy configuration")
        return policy

    def score(self, signals: SignalVector) -> RewardRecord:
        if not isinstance(signals, SignalVector):
            raise SchemaError("signals must be a SignalVector")
        values = {signal.name: signal.value for signal in signals.signals}
        functional = values.get(self.functional_signal)
        if not isinstance(functional, bool):
            raise SchemaError("functional signal must be a boolean")
        score = 0.0
        if functional:
            for name, weight in self.weights.items():
                if name not in values:
                    raise SchemaError("signal required by reward policy is missing: %s" % name)
                score += weight * _number(values[name], "signal.%s" % name)
        snapshot = signals.to_dict()
        return RewardRecord(1, self.digest, canonical_digest(snapshot), snapshot, functional, score)


# The public name is deliberately policy-oriented; only the deterministic
# functional gate is implemented by this kernel.
RewardPolicy = FunctionalGatePolicy


@dataclass(frozen=True)
class TrainingRequest:
    schema_version: int
    training_plan: str
    rewards: Tuple[RewardRecord, ...]
    request_digest: str = field(init=False)
    FIELDS: ClassVar[Tuple[str, ...]] = ("schema_version", "training_plan", "rewards", "request_digest")

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "training_plan", _profile_id(self.training_plan, "training_plan"))
        if not isinstance(self.rewards, (tuple, list)) or not all(isinstance(item, RewardRecord) for item in self.rewards):
            raise SchemaError("rewards must be RewardRecord values")
        object.__setattr__(self, "rewards", tuple(self.rewards))
        object.__setattr__(self, "request_digest", canonical_digest(self.to_dict(include_digest=False)))

    def to_dict(self, *, include_digest: bool = True) -> dict[str, Any]:
        result = {"schema_version": self.schema_version, "training_plan": self.training_plan,
                  "rewards": [record.to_dict() for record in self.rewards]}
        if include_digest:
            result["request_digest"] = self.request_digest
        return result

    @classmethod
    def from_dict(cls, data: Any) -> "TrainingRequest":
        data = _strict(data, cls.FIELDS, "TrainingRequest")
        if not isinstance(data["rewards"], list):
            raise SchemaError("rewards must be a list")
        request = cls(data["schema_version"], data["training_plan"], tuple(RewardRecord.from_dict(item) for item in data["rewards"]))
        if data["request_digest"] != request.request_digest:
            raise SchemaError("training request digest does not match request")
        return request


@dataclass(frozen=True)
class TrainingResult:
    """Strict, portable result returned by every trainer adapter."""
    schema_version: int
    adapter_id: str
    adapter_version: str
    checkpoint: CheckpointArtifact
    request_digest: str
    metrics: Mapping[str, Any]
    FIELDS: ClassVar[Tuple[str, ...]] = ("schema_version", "adapter_id", "adapter_version", "checkpoint", "request_digest", "metrics")

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "adapter_id", _identifier(self.adapter_id, "adapter_id"))
        object.__setattr__(self, "adapter_version", _profile_id(self.adapter_version, "adapter_version"))
        if not isinstance(self.checkpoint, CheckpointArtifact):
            raise SchemaError("checkpoint must be a CheckpointArtifact")
        object.__setattr__(self, "request_digest", _digest(self.request_digest, "request_digest"))
        if not isinstance(self.metrics, Mapping):
            raise SchemaError("metrics must be a mapping")
        object.__setattr__(self, "metrics", _frozen_json(self.metrics, "metrics"))

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version, "adapter_id": self.adapter_id,
                "adapter_version": self.adapter_version, "checkpoint": self.checkpoint.to_dict(),
                "request_digest": self.request_digest, "metrics": _plain_json(self.metrics)}

    @classmethod
    def from_dict(cls, data: Any, request: Optional[TrainingRequest] = None) -> "TrainingResult":
        data = _strict(data, cls.FIELDS, "TrainingResult")
        result = cls(data["schema_version"], data["adapter_id"], data["adapter_version"],
                     CheckpointArtifact.from_dict(data["checkpoint"]), data["request_digest"], data["metrics"])
        if request is not None:
            if not isinstance(request, TrainingRequest):
                raise SchemaError("request must be a TrainingRequest")
            if result.request_digest != request.request_digest:
                raise SchemaError("training result request_digest does not match request")
        return result


@runtime_checkable
class TrainerAdapter(Protocol):
    """Translate a sealed training request to one runtime implementation."""
    adapter_id: str
    adapter_version: str

    def train(self, request: TrainingRequest) -> TrainingResult: ...


class FakeTrainerAdapter:
    """In-memory contract-test adapter; no process, target, or framework use."""
    def __init__(self, adapter_id: str = "fake") -> None:
        self.adapter_id = _identifier(adapter_id, "adapter_id")
        self.adapter_version = "fake/v1"
        self.requests = []

    def train(self, request: TrainingRequest) -> TrainingResult:
        if not isinstance(request, TrainingRequest):
            raise SchemaError("trainer request must be a TrainingRequest")
        self.requests.append(request)
        checkpoint = CheckpointArtifact(1, "checkpoint", "checkpoints/fake", canonical_digest({"adapter_id": self.adapter_id}))
        return TrainingResult(1, self.adapter_id, self.adapter_version, checkpoint, request.request_digest, {"accepted": 1})


class AlternateFakeTrainerAdapter(FakeTrainerAdapter):
    """Second independent fake implementation for result-schema compatibility tests."""
    def __init__(self, adapter_id: str = "alternate") -> None:
        super().__init__(adapter_id)
        self.adapter_version = "alternate/v1"

    def train(self, request: TrainingRequest) -> TrainingResult:
        if not isinstance(request, TrainingRequest):
            raise SchemaError("trainer request must be a TrainingRequest")
        self.requests.append(request)
        checkpoint = CheckpointArtifact(1, "checkpoint", "checkpoints/alternate", canonical_digest({"adapter_id": self.adapter_id}))
        return TrainingResult(1, self.adapter_id, self.adapter_version, checkpoint, request.request_digest, {"accepted": 1})


def submit_training(spec: Any, registry: Any, adapter: TrainerAdapter, request: TrainingRequest) -> Optional[TrainingResult]:
    """Resolve and invoke a training target only when the spec enables training."""
    if not isinstance(request, TrainingRequest):
        raise SchemaError("request must be a TrainingRequest")
    spec_plan = getattr(spec, "training_plan", None)
    if spec_plan is None:
        return None
    if spec_plan != request.training_plan:
        raise SchemaError("request training_plan does not match experiment spec")
    target_id = getattr(getattr(spec, "targets", None), "training", None)
    if not target_id:
        raise SchemaError("enabled training requires a training target")
    try:
        adapter_id = _identifier(adapter.adapter_id, "adapter_id")
        adapter_version = _profile_id(adapter.adapter_version, "adapter_version")
    except (AttributeError, TypeError) as exc:
        raise SchemaError("trainer adapter has invalid identity") from exc
    # Resolution is intentional after the disabled guard: disabled specs must
    # not contact or even resolve a training target.
    registry.resolve(target_id)
    result = adapter.train(request)
    if not isinstance(result, TrainingResult):
        raise SchemaError("trainer adapter must return a TrainingResult")
    if result.request_digest != request.request_digest:
        raise SchemaError("training result request_digest does not match request")
    if result.adapter_id != adapter_id or result.adapter_version != adapter_version:
        raise SchemaError("training result adapter identity does not match adapter")
    return result


def build_checkpoint_evaluation(checkpoint: Any, split: str) -> dict[str, Any]:
    """Create a held-out-only generation plan from checkpoint lineage alone."""
    if split != "held_out":
        raise SchemaError("checkpoint evaluation split must be held_out")
    if not isinstance(checkpoint, CheckpointArtifact):
        raise SchemaError("checkpoint must be a CheckpointArtifact")
    digest = checkpoint.digest
    lineage = {"checkpoint_digest": digest}
    base = {"schema_version": 1, "kind": "checkpoint_evaluation", "split": "held_out",
            "checkpoint_lineage": lineage, "generation": {"checkpoint_digest": digest}}
    return {**base, "request_digest": canonical_digest(base)}
