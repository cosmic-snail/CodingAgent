"""Portable, versioned declarations for experiment execution."""
from __future__ import annotations

import hashlib
import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar, Mapping

import yaml

from .contracts import SchemaError, _plain_json, _strict, _version


_DEPLOYMENT_KEYS = frozenset({
    "host", "hostname", "address", "user", "ssh", "provider", "instance",
    "endpoint", "cwd", "path",
})
_URL_RE = re.compile(r"(?:https?|ssh)://", re.IGNORECASE)
_IP_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.-])(?:\d{1,3}\.){3}\d{1,3}(?![A-Za-z0-9_.-])")


def _logical_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise SchemaError(f"{field_name} must be a non-empty logical ID")
    if any(not part or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", part) for part in value.split("/")):
        raise SchemaError(f"{field_name} must be a safe logical ID")
    _reject_portable(value, field_name)
    return value


def _reject_portable(value: Any, field_name: str) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise SchemaError(f"{field_name} keys must be strings")
            if key.lower() in _DEPLOYMENT_KEYS:
                raise SchemaError(f"{field_name} must not contain deployment metadata")
            _reject_portable(key, field_name)
            _reject_portable(item, field_name)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_portable(item, field_name)
    elif isinstance(value, str):
        if value.startswith(("/", "\\")) or re.match(r"[A-Za-z]:[\\/]", value):
            raise SchemaError(f"{field_name} must not contain absolute paths")
        if _URL_RE.search(value) or "@" in value:
            raise SchemaError(f"{field_name} must not contain remote addresses")
        for match in _IP_TOKEN_RE.finditer(value):
            try:
                ipaddress.ip_address(match.group())
            except ValueError:
                continue
            raise SchemaError(f"{field_name} must not contain IP addresses")


@dataclass(frozen=True)
class TargetBindings:
    generation: str | None
    evaluation: str | None
    training: str | None
    FIELDS: ClassVar[tuple[str, ...]] = ("generation", "evaluation", "training")

    def __post_init__(self) -> None:
        for name in self.FIELDS:
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _logical_id(value, f"targets.{name}"))

    def to_dict(self) -> dict[str, str | None]:
        return {name: getattr(self, name) for name in self.FIELDS}

    @classmethod
    def from_dict(cls, data: Any) -> "TargetBindings":
        return cls(**_strict(data, cls.FIELDS, "targets"))


@dataclass(frozen=True)
class SplitBindings:
    train: str | None
    development: str | None
    held_out: str | None
    FIELDS: ClassVar[tuple[str, ...]] = ("train", "development", "held_out")

    def __post_init__(self) -> None:
        values = []
        for name in self.FIELDS:
            value = getattr(self, name)
            if value is not None:
                value = _logical_id(value, f"splits.{name}")
                object.__setattr__(self, name, value)
                values.append(value)
        if len(values) != len(set(values)):
            raise SchemaError("non-null split bindings must be pairwise disjoint")

    def to_dict(self) -> dict[str, str | None]:
        return {name: getattr(self, name) for name in self.FIELDS}

    @classmethod
    def from_dict(cls, data: Any) -> "SplitBindings":
        return cls(**_strict(data, cls.FIELDS, "splits"))


def _artifact_policy(value: Any) -> Mapping[str, str]:
    value = _strict(value, ("store",), "artifact_policy")
    return MappingProxyType({"store": _logical_id(value["store"], "artifact_policy.store")})


@dataclass(frozen=True)
class ExperimentSpec:
    schema_version: int
    experiment_id: str
    domain_profile: str
    task_release: str
    generation_plan: str
    evaluation_plan: str
    training_plan: str | None
    targets: TargetBindings
    splits: SplitBindings
    artifact_policy: Mapping[str, str]
    source_digest: str = field(init=False, repr=False, compare=False, default="")
    FIELDS: ClassVar[tuple[str, ...]] = (
        "schema_version", "experiment_id", "domain_profile", "task_release",
        "generation_plan", "evaluation_plan", "training_plan", "targets", "splits",
        "artifact_policy",
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "schema_version", _version(self.schema_version))
        for name in ("experiment_id", "domain_profile", "task_release", "generation_plan", "evaluation_plan"):
            object.__setattr__(self, name, _logical_id(getattr(self, name), name))
        if self.training_plan is not None:
            object.__setattr__(self, "training_plan", _logical_id(self.training_plan, "training_plan"))
        if not isinstance(self.targets, TargetBindings) or not isinstance(self.splits, SplitBindings):
            raise SchemaError("targets and splits must be binding objects")
        object.__setattr__(self, "artifact_policy", _artifact_policy(self.artifact_policy))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version, "experiment_id": self.experiment_id,
            "domain_profile": self.domain_profile, "task_release": self.task_release,
            "generation_plan": self.generation_plan, "evaluation_plan": self.evaluation_plan,
            "training_plan": self.training_plan, "targets": self.targets.to_dict(),
            "splits": self.splits.to_dict(), "artifact_policy": _plain_json(self.artifact_policy),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ExperimentSpec":
        _reject_portable(data, "ExperimentSpec")
        data = _strict(data, cls.FIELDS, "ExperimentSpec")
        return cls(
            schema_version=data["schema_version"], experiment_id=data["experiment_id"],
            domain_profile=data["domain_profile"], task_release=data["task_release"],
            generation_plan=data["generation_plan"], evaluation_plan=data["evaluation_plan"],
            training_plan=data["training_plan"], targets=TargetBindings.from_dict(data["targets"]),
            splits=SplitBindings.from_dict(data["splits"]), artifact_policy=data["artifact_policy"],
        )


def load_experiment_spec(path: str | Path) -> ExperimentSpec:
    """Load one YAML declaration and retain a digest of its exact source bytes."""
    raw = Path(path).read_bytes()
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise SchemaError("experiment YAML is invalid") from exc
    spec = ExperimentSpec.from_dict(data)
    object.__setattr__(spec, "source_digest", "sha256:" + hashlib.sha256(raw).hexdigest())
    return spec
