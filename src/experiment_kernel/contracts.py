"""Portable, schema-versioned data contracts for experiment execution."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, ClassVar, Mapping, Sequence

from .canonical import sha256_digest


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
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise SchemaError("schema_version must be a positive integer")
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


def _logical_path(value: Any, field: str = "path") -> str:
    value = _text(value, field)
    if value.startswith(("/", "\\")) or "\\" in value:
        raise SchemaError(f"{field} must be a safe logical path")
    parts = value.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise SchemaError(f"{field} must be a safe logical path")
    return value


def _digest(value: Any, field: str = "digest") -> str:
    value = _text(value, field)
    if not _DIGEST_RE.fullmatch(value):
        raise SchemaError(f"{field} must be a sha256 digest")
    return value


def _mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise SchemaError(f"{field} must be an object with string keys")
    return MappingProxyType({key: _frozen_json(item, f"{field}.{key}") for key, item in value.items()})


def _reject_environment_keys(value: Any, field: str) -> None:
    """Reject deployment metadata anywhere in an identity-bearing JSON object."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key.lower() in {"host", "address", "user"}:
                raise SchemaError(f"{field} must not contain deployment metadata")
            _reject_environment_keys(item, field)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_environment_keys(item, field)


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
class Candidate:
    schema_version: int
    task_id: str
    model: str
    prompt: str
    sampling: Mapping[str, Any]
    seed: Any
    content_identities: Mapping[str, str]
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "task_id", "model", "prompt", "sampling", "seed", "content_identities")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        object.__setattr__(self, "task_id", _identifier(self.task_id, "task_id"))
        object.__setattr__(self, "model", _text(self.model, "model"))
        object.__setattr__(self, "prompt", _text(self.prompt, "prompt"))
        object.__setattr__(self, "sampling", _mapping(self.sampling, "sampling"))
        _reject_environment_keys(self.sampling, "sampling")
        object.__setattr__(self, "seed", _frozen_json(self.seed, "seed"))
        identities = _mapping(self.content_identities, "content_identities")
        for key, value in identities.items():
            if key.lower() in {"host", "address", "user"}:
                raise SchemaError("content_identities must not contain deployment metadata")
            _logical_path(key, "content_identities key")
            _digest(value, f"content_identities.{key}")
        object.__setattr__(self, "content_identities", identities)
    def to_dict(self): return {"schema_version": self.schema_version, "task_id": self.task_id, "model": self.model, "prompt": self.prompt, "sampling": _plain_json(self.sampling), "seed": _plain_json(self.seed), "content_identities": _plain_json(self.content_identities)}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "Candidate"); return cls(**data)
    @property
    def identity(self):
        return sha256_digest({
            "task_id": self.task_id, "model": self.model, "prompt": self.prompt,
            "sampling": _plain_json(self.sampling), "seed": _plain_json(self.seed),
            "content_identities": _plain_json(self.content_identities),
        })
    @property
    def candidate_id(self): return self.identity


@dataclass(frozen=True)
class StageResult:
    schema_version: int
    stage: str
    status: StageStatus
    detail: str | None = None
    FIELDS: ClassVar[tuple[str, ...]] = ("schema_version", "stage", "status", "detail")
    def __post_init__(self):
        object.__setattr__(self, "schema_version", _version(self.schema_version)); object.__setattr__(self, "stage", _identifier(self.stage, "stage"))
        try: object.__setattr__(self, "status", StageStatus(self.status))
        except ValueError as exc: raise SchemaError("status is invalid") from exc
        if self.detail is not None and not isinstance(self.detail, str): raise SchemaError("detail must be a string or null")
    @property
    def is_candidate_failure(self): return self.status is StageStatus.FAIL
    def to_dict(self): return {"schema_version": self.schema_version, "stage": self.stage, "status": self.status.value, "detail": self.detail}
    @classmethod
    def from_dict(cls, data): data = _strict(data, cls.FIELDS, "StageResult"); return cls(**data)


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
    def __post_init__(self): object.__setattr__(self, "schema_version", _version(self.schema_version)); object.__setattr__(self, "name", _identifier(self.name, "name")); object.__setattr__(self, "value", _frozen_json(self.value, "value"))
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
        object.__setattr__(self, "checkpoints", tuple(self.checkpoints))
    def to_dict(self): return {"schema_version": self.schema_version, "task": self.task.to_dict(), "candidate": self.candidate.to_dict(), "evidence": self.evidence.to_dict(), "signals": self.signals.to_dict(), "checkpoints": [x.to_dict() for x in self.checkpoints]}
    @classmethod
    def from_dict(cls, data):
        data = _strict(data, cls.FIELDS, "RunManifest")
        return cls(data["schema_version"], TaskSpec.from_dict(data["task"]), Candidate.from_dict(data["candidate"]), ExecutionEvidence.from_dict(data["evidence"]), SignalVector.from_dict(data["signals"]), tuple(CheckpointArtifact.from_dict(x) for x in data["checkpoints"]))
