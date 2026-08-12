"""Portable, schema-versioned data contracts for experiment execution."""
from __future__ import annotations

import json
import hashlib
import re
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, ClassVar, Mapping, Sequence

from .canonical import canonical_digest


class SchemaError(ValueError):
    """An input does not satisfy a public data contract."""


class CapabilityError(RuntimeError):
    """A requested capability is unavailable."""


class OracleError(RuntimeError):
    """An oracle could not produce a trustworthy result."""


class InfrastructureError(RuntimeError):
    """Execution infrastructure failed independently of a candidate."""


class StageStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    SKIPPED = "skipped"
    UNAVAILABLE = "unavailable"
    ORACLE_ERROR = "oracle_error"
    INFRASTRUCTURE_ERROR = "infrastructure_error"


_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_IDENTIFIER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_METRIC_COMPONENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]*\Z")
_PROFILE_VERSION_RE = re.compile(r"v[1-9][0-9]*\Z")
_SAMPLING_KEYS = frozenset({
    "temperature", "top_p", "top_k", "min_p", "max_tokens", "max_output_tokens",
    "stop", "n", "seed", "presence_penalty", "frequency_penalty", "repetition_penalty",
})
_DEPLOYMENT_KEYS = frozenset({"host", "hostname", "host_name", "address", "user", "endpoint", "url", "cwd"})


def _json_value(value: Any, field: str = "value") -> Any:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        return json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise SchemaError(f"{field} must contain only JSON values") from exc


def _frozen_json(value: Any, field: str = "value") -> Any:
    value = _json_value(value, field)
    if isinstance(value, dict):
        return MappingProxyType({key: _frozen_json(item, field) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_frozen_json(item, field) for item in value)
    return value


def _plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain_json(item) for item in value]
    return value


def _version(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value != 1:
        raise SchemaError("schema_version must be exactly 1")
    return value


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise SchemaError(f"{field} must be a non-empty string")
    return value


def _identifier(value: Any, field: str) -> str:
    value = _text(value, field)
    if not _IDENTIFIER_RE.fullmatch(value) or value in {".", ".."}:
        raise SchemaError(f"{field} must be a safe identifier")
    return value


def _metric_name(value: Any, field: str) -> str:
    """Accept an identifier or a two-part, portable namespaced metric name."""
    value = _text(value, field)
    parts = value.split("/")
    if len(parts) == 1:
        return _identifier(value, field)
    if len(parts) != 2 or not all(_METRIC_COMPONENT_RE.fullmatch(part) for part in parts):
        raise SchemaError(f"{field} must be a safe metric name")
    return value


def _profile_id(value: Any, field: str = "profile_id") -> str:
    """Validate a portable, versioned logical profile ID."""
    value = _text(value, field)
    parts = value.split("/")
    if len(parts) != 2:
        raise SchemaError(f"{field} must be a versioned logical profile ID")
    _identifier(parts[0], field)
    if not _PROFILE_VERSION_RE.fullmatch(parts[1]):
        raise SchemaError(f"{field} must end in a positive vN version")
    return value


def _logical_path(value: Any, field: str = "path") -> str:
    value = _text(value, field)
    if _is_absolute_path(value) or "\\" in value:
        raise SchemaError(f"{field} must be a safe logical path")
    parts = value.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise SchemaError(f"{field} must be a safe logical path")
    return value


def _is_absolute_path(value: str) -> bool:
    return value.startswith(("/", "\\")) or bool(re.match(r"[A-Za-z]:", value))


def _digest(value: Any, field: str = "digest") -> str:
    value = _text(value, field)
    if not _DIGEST_RE.fullmatch(value):
        raise SchemaError(f"{field} must be a sha256 digest")
    return value


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise SchemaError(f"{field} must be an object with string keys")
    return MappingProxyType({key: _frozen_json(item, f"{field}.{key}") for key, item in value.items()})


def _reject_nonportable_data(value: Any, field: str) -> None:
    """Reject deployment metadata and absolute paths in identity-bearing data."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise SchemaError(f"{field} keys must be strings")
            if key.lower() in _DEPLOYMENT_KEYS:
                raise SchemaError(f"{field} must not contain deployment metadata")
            if _is_absolute_path(key):
                raise SchemaError(f"{field} must not contain absolute paths")
            _reject_nonportable_data(item, field)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_nonportable_data(item, field)
    elif isinstance(value, str) and _is_absolute_path(value):
        raise SchemaError(f"{field} must not contain absolute paths")


def _strict(data: Any, fields: Sequence[str], name: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise SchemaError(f"{name} must be an object")
    unknown = set(data) - set(fields)
    missing = set(fields) - set(data)
    if unknown:
        raise SchemaError(f"{name} has unknown fields: {', '.join(sorted(unknown))}")
    if missing:
        raise SchemaError(f"{name} is missing fields: {', '.join(sorted(missing))}")
    return data


def _sampling(value: Any) -> Mapping[str, Any]:
    value = _mapping(value, "sampling")
    unknown = set(value) - _SAMPLING_KEYS
    if unknown:
        raise SchemaError(f"sampling has unsupported keys: {', '.join(sorted(unknown))}")
    _reject_nonportable_data(value, "sampling")
    return value


@dataclass(frozen=True)
class TaskSpec:
    schema_version: int
    task_id: str
    specification: Mapping[str, Any]
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "task_id", "specification")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "task_id", _identifier(self.task_id, "task_id"))
        object.__setattr__(self, "specification", _mapping(self.specification, "specification"))
    def to_dict(self): return {"schema_version": self.schema_version, "task_id": self.task_id, "specification": _plain_json(self.specification)}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "TaskSpec"); return cls(**data)


@dataclass(frozen=True)
class OracleSpec:
    """A cross-domain oracle requested by a domain profile."""
    schema_version: int
    oracle_id: str
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "oracle_id")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "oracle_id", _identifier(self.oracle_id, "oracle_id"))
    def to_dict(self): return {"schema_version": self.schema_version, "oracle_id": self.oracle_id}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "OracleSpec"); return cls(**data)


@dataclass(frozen=True)
class StageSpec:
    """A cross-domain evaluation stage requested by a domain profile."""
    schema_version: int
    stage_id: str
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "stage_id")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "stage_id", _identifier(self.stage_id, "stage_id"))
    def to_dict(self): return {"schema_version": self.schema_version, "stage_id": self.stage_id}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "StageSpec"); return cls(**data)


@dataclass(frozen=True)
class MetricSpec:
    """Aggregation semantics for one profile-owned metric."""
    schema_version: int
    name: str
    aggregation: str
    numerator_signal: str | None = None
    denominator_signal: str | None = None
    FIELDS: ClassVar[tuple[str, ...]] = (
        "schema_version", "name", "aggregation", "numerator_signal", "denominator_signal",
    )
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "name", _metric_name(self.name, "name"))
        if self.aggregation not in {"task_average", "pooled_ratio"}:
            raise SchemaError("aggregation is invalid")
        if self.aggregation == "pooled_ratio":
            if self.numerator_signal is None or self.denominator_signal is None:
                raise SchemaError("pooled_ratio metrics require numerator and denominator signals")
            object.__setattr__(self, "numerator_signal", _metric_name(self.numerator_signal, "numerator_signal"))
            object.__setattr__(self, "denominator_signal", _metric_name(self.denominator_signal, "denominator_signal"))
        elif self.numerator_signal is not None or self.denominator_signal is not None:
            raise SchemaError("task_average metrics cannot define ratio signals")
    def to_dict(self): return {"schema_version": self.schema_version, "name": self.name, "aggregation": self.aggregation, "numerator_signal": self.numerator_signal, "denominator_signal": self.denominator_signal}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "MetricSpec"); return cls(**data)


@dataclass(frozen=True)
class MetricPolicy:
    """The aggregation definitions for profile-owned metrics."""
    schema_version: int
    metric_specs: tuple[MetricSpec, ...]
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "metric_specs")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        if not isinstance(self.metric_specs, (list, tuple)) or not all(isinstance(spec, MetricSpec) for spec in self.metric_specs):
            raise SchemaError("metric_specs must be MetricSpec values")
        names = tuple(spec.name for spec in self.metric_specs)
        if len(set(names)) != len(names):
            raise SchemaError("metric_specs must have unique names")
        object.__setattr__(self, "metric_specs", tuple(self.metric_specs))
    def to_dict(self): return {"schema_version": self.schema_version, "metric_specs": [spec.to_dict() for spec in self.metric_specs]}
    @classmethod
    def from_dict(cls, data):
        data = _strict(data, cls.FIELDS, "MetricPolicy")
        return cls(data["schema_version"], tuple(MetricSpec.from_dict(spec) for spec in data["metric_specs"]))


@dataclass(frozen=True)
class Candidate:
    schema_version: int
    task_id: str
    model: str
    prompt: str
    sampling: Mapping[str, Any]
    seed: Any
    content_identities: Mapping[str, str]
    task_revision: str | None = None
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "task_id", "model", "prompt", "sampling", "seed", "content_identities", "task_revision")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "task_id", _identifier(self.task_id, "task_id"))
        object.__setattr__(self, "model", _text(self.model, "model"))
        object.__setattr__(self, "prompt", _text(self.prompt, "prompt"))
        _reject_nonportable_data(self.model, "model")
        _reject_nonportable_data(self.prompt, "prompt")
        object.__setattr__(self, "sampling", _sampling(self.sampling))
        object.__setattr__(self, "seed", _frozen_json(self.seed, "seed"))
        _reject_nonportable_data(self.seed, "seed")
        identities = _mapping(self.content_identities, "content_identities")
        _reject_nonportable_data(identities, "content_identities")
        for key, value in identities.items():
            if key.lower() in {"host", "address", "user"}:
                raise SchemaError("content_identities must not contain deployment metadata")
            _logical_path(key, "content_identities key")
            _digest(value, f"content_identities.{key}")
        object.__setattr__(self, "content_identities", identities)
        if self.task_revision is not None:
            object.__setattr__(self, "task_revision", _text(self.task_revision, "task_revision"))
            _reject_nonportable_data(self.task_revision, "task_revision")
    def to_dict(self): return {"schema_version": self.schema_version, "task_id": self.task_id, "model": self.model, "prompt": self.prompt, "sampling": _plain_json(self.sampling), "seed": _plain_json(self.seed), "content_identities": _plain_json(self.content_identities), "task_revision": self.task_revision}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "Candidate"); return cls(**data)
    @property
    def identity(self):
        return canonical_digest({
            "task_id": self.task_id, "model": self.model, "prompt": self.prompt,
            "sampling": _plain_json(self.sampling), "seed": _plain_json(self.seed),
            "content_identities": _plain_json(self.content_identities), "task_revision": self.task_revision,
        })
    @property
    def candidate_id(self): return self.identity
    @classmethod
    def create(cls, task_id, task_revision, model_id, prompt_digest, sampling, seed, raw_response: bytes, sources: Mapping[str, bytes]):
        """Build a portable candidate from content bytes and their stable identities."""
        _text(task_revision, "task_revision")
        _digest(prompt_digest, "prompt_digest")
        if not isinstance(raw_response, bytes):
            raise SchemaError("raw_response must be bytes")
        if not isinstance(sources, Mapping):
            raise SchemaError("sources must be an object")
        _reject_nonportable_data(sources, "sources")
        identities = {"raw_response": "sha256:" + hashlib.sha256(raw_response).hexdigest()}
        for path, content in sources.items():
            _logical_path(path, "source path")
            if not isinstance(content, bytes):
                raise SchemaError("source content must be bytes")
            identities[f"source/{path}"] = "sha256:" + hashlib.sha256(content).hexdigest()
        return cls(1, task_id, model_id, prompt_digest, sampling, seed, identities, task_revision)


@dataclass(frozen=True)
class StageResult:
    schema_version: int
    stage: str
    status: StageStatus
    detail: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "stage", "status", "detail", "payload")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version)); object.__setattr__(self, "stage", _identifier(self.stage, "stage"))
        try: object.__setattr__(self, "status", StageStatus(self.status))
        except ValueError as exc: raise SchemaError("status is invalid") from exc
        if self.detail is not None and not isinstance(self.detail, str): raise SchemaError("detail must be a string or null")
        object.__setattr__(self, "payload", _mapping(self.payload, "payload"))
    @property
    def is_candidate_failure(self): return self.status is StageStatus.FAIL
    def to_dict(self): return {"schema_version": self.schema_version, "stage": self.stage, "status": self.status.value, "detail": self.detail, "payload": _plain_json(self.payload)}
    @classmethod
    def from_dict(cls, data):
        # Payload was added after v1 records were already serialized.  Missing
        # payload therefore means the immutable empty object for those records.
        if isinstance(data, Mapping) and "payload" not in data:
            data = {**data, "payload": {}}
        data = _strict(data, cls.FIELDS, "StageResult")
        return cls(**data)


@dataclass(frozen=True)
class ExecutionEvidence:
    schema_version: int
    candidate_id: str
    stages: tuple[StageResult, ...]
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "candidate_id", "stages")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version)); object.__setattr__(self, "candidate_id", _digest(self.candidate_id, "candidate_id"))
        if not isinstance(self.stages, (list, tuple)) or not all(isinstance(x, StageResult) for x in self.stages): raise SchemaError("stages must be StageResult values")
        object.__setattr__(self, "stages", tuple(self.stages))
    def to_dict(self): return {"schema_version": self.schema_version, "candidate_id": self.candidate_id, "stages": [x.to_dict() for x in self.stages]}
    @classmethod
    def from_dict(cls, data):
        data = _strict(data, cls.FIELDS, "ExecutionEvidence"); return cls(data["schema_version"], data["candidate_id"], tuple(StageResult.from_dict(x) for x in data["stages"]))


@dataclass(frozen=True)
class NamedSignal:
    schema_version: int
    name: str
    value: Any
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "name", "value")
    def __post_init__(self): object.__setattr__(self, "schema_version", _version(self.schema_version)); object.__setattr__(self, "name", _metric_name(self.name, "name")); object.__setattr__(self, "value", _frozen_json(self.value, "value"))
    def to_dict(self): return {"schema_version": self.schema_version, "name": self.name, "value": _plain_json(self.value)}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "NamedSignal"); return cls(**data)


@dataclass(frozen=True)
class SignalVector:
    schema_version: int
    signals: tuple[NamedSignal, ...]
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "signals")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        if not isinstance(self.signals, (list, tuple)) or not all(isinstance(x, NamedSignal) for x in self.signals): raise SchemaError("signals must be NamedSignal values")
        object.__setattr__(self, "signals", tuple(self.signals))
    def to_dict(self): return {"schema_version": self.schema_version, "signals": [x.to_dict() for x in self.signals]}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "SignalVector"); return cls(data["schema_version"], tuple(NamedSignal.from_dict(x) for x in data["signals"]))


@dataclass(frozen=True)
class CheckpointArtifact:
    schema_version: int
    name: str
    path: str
    digest: str
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "name", "path", "digest")
    def __post_init__(self): object.__setattr__(self, "schema_version", _version(self.schema_version)); object.__setattr__(self, "name", _identifier(self.name, "name")); object.__setattr__(self, "path", _logical_path(self.path)); object.__setattr__(self, "digest", _digest(self.digest))
    def to_dict(self): return {"schema_version": self.schema_version, "name": self.name, "path": self.path, "digest": self.digest}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "CheckpointArtifact"); return cls(**data)


@dataclass(frozen=True)
class RunManifest:
    schema_version: int
    task: TaskSpec
    candidate: Candidate
    evidence: ExecutionEvidence
    signals: SignalVector
    checkpoints: tuple[CheckpointArtifact, ...]
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "task", "candidate", "evidence", "signals", "checkpoints")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        if not all((isinstance(self.task, TaskSpec), isinstance(self.candidate, Candidate), isinstance(self.evidence, ExecutionEvidence), isinstance(self.signals, SignalVector))): raise SchemaError("manifest members have invalid types")
        if not isinstance(self.checkpoints, (list, tuple)) or not all(isinstance(x, CheckpointArtifact) for x in self.checkpoints): raise SchemaError("checkpoints must be CheckpointArtifact values")
        if self.candidate.task_id != self.task.task_id:
            raise SchemaError("candidate.task_id must match task.task_id")
        if self.evidence.candidate_id != self.candidate.candidate_id:
            raise SchemaError("evidence.candidate_id must match candidate identity")
        object.__setattr__(self, "checkpoints", tuple(self.checkpoints))
    def to_dict(self): return {"schema_version": self.schema_version, "task": self.task.to_dict(), "candidate": self.candidate.to_dict(), "evidence": self.evidence.to_dict(), "signals": self.signals.to_dict(), "checkpoints": [x.to_dict() for x in self.checkpoints]}
    @classmethod
    def from_dict(cls, data):
        data = _strict(data, cls.FIELDS, "RunManifest")
        return cls(data["schema_version"], TaskSpec.from_dict(data["task"]), Candidate.from_dict(data["candidate"]), ExecutionEvidence.from_dict(data["evidence"]), SignalVector.from_dict(data["signals"]), tuple(CheckpointArtifact.from_dict(x) for x in data["checkpoints"]))
