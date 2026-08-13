"""Runtime execution-target inventory and fail-closed preflight binding."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, Mapping, Optional, Protocol, Tuple, Union, runtime_checkable
from urllib.parse import urlparse
import os
import re

import yaml

from .contracts import CapabilityError, SchemaError, _digest, _frozen_json, _plain_json, _strict
from .spec import _ExperimentLoader, ExperimentSpec


_ROLES = ("generation", "evaluation", "training")
_ENV_RE = re.compile(r"[A-Z_][A-Z0-9_]*\Z")
_SECRET_RE = re.compile(r"(?:secret|password|token|api[_-]?key|credential)", re.I)


def _id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*", value):
        raise SchemaError(f"{field} must be a safe logical ID")
    return value


@dataclass(frozen=True)
class CapabilityRequirement:
    os: Optional[str] = None
    features: FrozenSet[str] = frozenset()
    protocol_version: str = "v1"

    def __post_init__(self) -> None:
        if self.os is not None:
            _id(self.os, "capability requirement os")
        _id(self.protocol_version, "capability requirement protocol_version")
        object.__setattr__(self, "features", frozenset(_id(feature, "capability feature") for feature in self.features))

    def satisfied_by(self, manifest: "CapabilityManifest") -> bool:
        return (self.os is None or self.os == manifest.os) and self.features.issubset(manifest.features)


@dataclass(frozen=True)
class CapabilityManifest:
    os: str
    features: FrozenSet[str]
    revision: str
    observed_revision: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "os", _id(self.os, "capabilities.os"))
        object.__setattr__(self, "features", frozenset(_id(feature, "capabilities.features") for feature in self.features))
        object.__setattr__(self, "revision", _id(self.revision, "capabilities.revision"))
        if self.observed_revision is not None:
            object.__setattr__(self, "observed_revision", _id(self.observed_revision, "capabilities.observed_revision"))

    @property
    def current(self) -> bool:
        return self.observed_revision is None or self.observed_revision == self.revision


@dataclass(frozen=True)
class DeploymentBundle:
    digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "digest", _digest(self.digest, "deployment bundle digest"))


@dataclass(frozen=True)
class DeploymentReceipt:
    bundle_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "bundle_digest", _digest(self.bundle_digest, "deployment receipt digest"))


@dataclass(frozen=True)
class HealthReport:
    healthy: bool
    protocol: str
    protocol_version: str

    def __post_init__(self) -> None:
        if not isinstance(self.healthy, bool) or not isinstance(self.protocol, str) or not self.protocol:
            raise SchemaError("health report is invalid")
        _id(self.protocol_version, "health protocol_version")


@runtime_checkable
class ExecutionTarget(Protocol):
    target_id: str
    target_kind: str
    endpoint: str
    options: Mapping[str, Any]
    bundle: DeploymentBundle

    def capabilities(self) -> CapabilityManifest: ...
    def health(self) -> HealthReport: ...
    def prepare(self, bundle: DeploymentBundle) -> DeploymentReceipt: ...


@runtime_checkable
class GenerationTarget(ExecutionTarget, Protocol):
    """A target eligible for the generation role."""
    def generate(self, request: Mapping[str, Any]) -> Any: ...


@runtime_checkable
class EvaluationTarget(ExecutionTarget, Protocol):
    """A target eligible for the evaluation role."""
    def evaluate(self, request: Mapping[str, Any]) -> Any: ...


@runtime_checkable
class TrainingTarget(ExecutionTarget, Protocol):
    """A target eligible for the training role."""
    def train(self, request: Mapping[str, Any]) -> Any: ...


@dataclass(frozen=True)
class _InventoryTarget:
    target_id: str
    target_kind: str
    endpoint: str
    options: Mapping[str, Any]
    _capabilities: CapabilityManifest
    _health: HealthReport
    bundle: DeploymentBundle
    receipt: DeploymentReceipt
    credential_env: Optional[str] = None
    approval_token_env: Optional[str] = None
    execution_mode: str = "remote"
    receipt_declared: bool = False

    def capabilities(self) -> CapabilityManifest:
        return self._capabilities

    def health(self) -> HealthReport:
        return self._health

    def prepare(self, bundle: DeploymentBundle) -> DeploymentReceipt:
        return self.receipt

    def generate(self, request: Mapping[str, Any]) -> Any:
        raise CapabilityError("inventory target cannot generate directly")

    def evaluate(self, request: Mapping[str, Any]) -> Any:
        raise CapabilityError("inventory target cannot evaluate directly")

    def train(self, request: Mapping[str, Any]) -> Any:
        raise CapabilityError("inventory target cannot train directly")


@dataclass(frozen=True)
class TargetBinding:
    """An immutable, already-checked runtime binding; never part of a spec."""
    role: str
    target_id: str
    kind: str
    endpoint: str
    options: Mapping[str, Any]
    capabilities: CapabilityManifest
    bundle: DeploymentBundle
    receipt: DeploymentReceipt


@dataclass(frozen=True)
class TargetBindings:
    generation: TargetBinding
    evaluation: TargetBinding
    training: Optional[TargetBinding] = None


def _manifest(data: Any) -> CapabilityManifest:
    if not isinstance(data, Mapping) or set(data) - {"os", "features", "revision", "observed_revision"} or {"os", "features", "revision"} - set(data):
        raise SchemaError("capabilities has invalid fields")
    features = data["features"]
    if not isinstance(features, list) or not all(isinstance(value, str) for value in features):
        raise SchemaError("capabilities.features must be a list of strings")
    return CapabilityManifest(data["os"], frozenset(features), data["revision"], data.get("observed_revision"))


def _target(data: Any) -> _InventoryTarget:
    required = {"target_id", "kind", "endpoint", "options", "capabilities", "health", "deployment"}
    allowed = required | {"credential_env", "approval_token_env", "execution_mode"}
    if not isinstance(data, Mapping) or set(data) - allowed or required - set(data):
        raise SchemaError("target has invalid fields")
    target_id, kind = _id(data["target_id"], "target_id"), data["kind"]
    if kind not in _ROLES:
        raise SchemaError("target.kind must be a supported role")
    endpoint = data["endpoint"]
    _endpoint_scheme(endpoint)
    options = data["options"]
    if not isinstance(options, Mapping):
        raise SchemaError("target.options must be an object")
    try:
        options = _frozen_json(_plain_json(options), "target.options")
    except (SchemaError, TypeError, ValueError) as exc:
        raise SchemaError("target.options must be plain JSON") from exc
    credential_env = data.get("credential_env")
    if credential_env is not None and (not isinstance(credential_env, str) or not _ENV_RE.fullmatch(credential_env)):
        raise SchemaError("credential_env must be an environment-variable reference")
    approval_token_env = data.get("approval_token_env")
    if approval_token_env is not None and (not isinstance(approval_token_env, str) or not _ENV_RE.fullmatch(approval_token_env)):
        raise SchemaError("approval_token_env must be an environment-variable reference")
    execution_mode = data.get("execution_mode", "remote")
    if execution_mode not in {"remote", "fake_local"}:
        raise SchemaError("execution_mode must be remote or fake_local")
    health = _strict(data["health"], ("healthy", "protocol", "protocol_version"), "health")
    deployment = data["deployment"]
    if not isinstance(deployment, Mapping) or set(deployment) - {"bundle_digest", "receipt_bundle_digest"} or "bundle_digest" not in deployment:
        raise SchemaError("deployment has invalid fields")
    bundle = DeploymentBundle(deployment["bundle_digest"])
    receipt = DeploymentReceipt(deployment.get("receipt_bundle_digest", bundle.digest))
    return _InventoryTarget(target_id, kind, endpoint, options, _manifest(data["capabilities"]), HealthReport(**health), bundle, receipt, credential_env, approval_token_env, execution_mode, "receipt_bundle_digest" in deployment)


class TargetRegistry:
    """Runtime-only target registry. It never modifies portable declarations."""
    def __init__(self, targets: Tuple[ExecutionTarget, ...], requirements: Optional[Mapping[str, CapabilityRequirement]] = None):
        self._targets: Dict[str, ExecutionTarget] = {}
        for target in targets:
            target_id = _target_attribute(target, "target_id", "registering")
            target_kind = _target_attribute(target, "target_kind", "registering")
            if not isinstance(target_id, str) or not isinstance(target_kind, str):
                raise SchemaError("target has invalid runtime attributes")
            target_id = _id(target_id, "target_id")
            if target_kind not in _ROLES or target_id in self._targets:
                raise SchemaError("duplicate or invalid target")
            for name in ("endpoint", "options", "bundle", "capabilities", "health", "prepare"):
                value = _target_attribute(target, name, "registering")
                if name in {"capabilities", "health", "prepare"} and not callable(value):
                    raise SchemaError("target has invalid runtime methods")
            self._targets[target_id] = target
        default = CapabilityRequirement("linux", frozenset({"asan", "verified_no_network"}), "v1")
        self._requirements = {role: default for role in _ROLES}
        if requirements:
            for role, requirement in requirements.items():
                if role not in _ROLES or not isinstance(requirement, CapabilityRequirement):
                    raise SchemaError("invalid capability requirement")
                self._requirements[role] = requirement

    @classmethod
    def from_inventory(cls, path: Union[str, Path], requirements: Optional[Mapping[str, CapabilityRequirement]] = None, reject_unsafe: bool = True) -> "TargetRegistry":
        raw = Path(path).read_bytes()  # exactly one inventory read
        try:
            data = yaml.load(raw, Loader=_ExperimentLoader)
        except (yaml.YAMLError, RecursionError) as exc:
            raise SchemaError("target inventory YAML is invalid") from exc
        data = _strict(data, ("targets",), "inventory")
        if not isinstance(data["targets"], list):
            raise SchemaError("inventory.targets must be a list")
        if reject_unsafe:
            for target in data["targets"]:
                if not isinstance(target, Mapping):
                    continue
                credential_env = target.get("credential_env")
                if credential_env is not None and (not isinstance(credential_env, str) or not _ENV_RE.fullmatch(credential_env)):
                    raise SchemaError("credential_env must be an environment-variable reference")
                untrusted = dict(target)
                untrusted.pop("credential_env", None)
                untrusted.pop("approval_token_env", None)
                if _contains_raw_secret(untrusted):
                    raise SchemaError("target inventory contains a raw secret; use credential_env")
        return cls(tuple(_target(item) for item in data["targets"]), requirements)

    def resolve(self, target_id: str) -> ExecutionTarget:
        try:
            return self._targets[_id(target_id, "target_id")]
        except KeyError as exc:
            raise SchemaError(f"unknown target id: {target_id}") from exc

    def preflight(self, spec: ExperimentSpec) -> TargetBindings:
        if not isinstance(spec, ExperimentSpec):
            raise SchemaError("preflight requires an ExperimentSpec")
        bindings = {role: self._bind(role, getattr(spec.targets, role)) for role in _ROLES if getattr(spec.targets, role) is not None}
        return TargetBindings(bindings["generation"], bindings["evaluation"], bindings.get("training"))

    def preflight_all(self) -> Tuple[TargetBinding, ...]:
        """Validate every configured target before a spec-less resume."""
        return tuple(self._bind(target.target_kind, target_id) for target_id, target in self._targets.items())

    def _bind(self, role: str, target_id: str) -> TargetBinding:
        target = self.resolve(target_id)
        target_kind = _target_attribute(target, "target_kind", "preflight")
        endpoint = _target_attribute(target, "endpoint", "preflight")
        options = _target_attribute(target, "options", "preflight")
        if target_kind != role:
            raise SchemaError(f"target {target_id} is not a {role} target")
        report = _target_call(target, "health", target_id)
        capabilities = _target_call(target, "capabilities", target_id)
        if not isinstance(report, HealthReport) or not report.healthy:
            raise SchemaError(f"target {target_id} is unhealthy")
        scheme = _endpoint_scheme(endpoint)
        if report.protocol != scheme:
            raise SchemaError(f"target {target_id} health protocol does not match endpoint")
        if report.protocol_version != self._requirements[role].protocol_version:
            raise SchemaError(f"target {target_id} health protocol version does not match requirement")
        if not isinstance(capabilities, CapabilityManifest) or not capabilities.current or not self._requirements[role].satisfied_by(capabilities):
            raise SchemaError(f"target {target_id} has stale or insufficient capabilities")
        bundle = _target_attribute(target, "bundle", "preflight")
        if not isinstance(bundle, DeploymentBundle):
            raise SchemaError(f"target {target_id} has no expected deployment bundle")
        receipt = _target_call(target, "prepare", target_id, bundle)
        if not isinstance(receipt, DeploymentReceipt) or receipt.bundle_digest != bundle.digest:
            raise SchemaError(f"target {target_id} has no valid deployment receipt")
        try:
            sealed_options = _frozen_json(_plain_json(options), "target.options")
        except (SchemaError, TypeError, ValueError) as exc:
            raise SchemaError(f"target {target_id} has invalid options") from exc
        return TargetBinding(role, target_id, target_kind, endpoint, sealed_options, capabilities, bundle, receipt)


def _target_attribute(target: object, name: str, operation: str) -> Any:
    try:
        return getattr(target, name)
    except (SchemaError, CapabilityError):
        raise
    except Exception as exc:
        raise SchemaError(f"target {operation} failed while accessing {name}") from exc


def _target_call(target: ExecutionTarget, name: str, target_id: str, *args: Any) -> Any:
    method = _target_attribute(target, name, "preflight")
    if not callable(method):
        raise SchemaError(f"target {target_id} has non-callable {name}")
    try:
        return method(*args)
    except (SchemaError, CapabilityError):
        raise
    except Exception as exc:
        raise SchemaError(f"target {target_id} preflight {name} failed") from exc


def _endpoint_scheme(endpoint: Any) -> str:
    if not isinstance(endpoint, str):
        raise SchemaError("target.endpoint must be an http(s) endpoint")
    try:
        parsed = urlparse(endpoint)
        hostname = parsed.hostname
        port = parsed.port  # force validation of non-numeric and out-of-range ports
    except ValueError as exc:
        raise SchemaError("target.endpoint must be an http(s) endpoint") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not hostname or "@" in parsed.netloc or parsed.query or parsed.fragment or port == 0:
        raise SchemaError("target.endpoint must be an http(s) endpoint without userinfo")
    return parsed.scheme


def _contains_raw_secret(value: Any, key: str = "") -> bool:
    if key and _SECRET_RE.search(key):
        return True
    if isinstance(value, Mapping):
        return any(_contains_raw_secret(item, str(name)) for name, item in value.items())
    if isinstance(value, list):
        return any(_contains_raw_secret(item) for item in value)
    return False
