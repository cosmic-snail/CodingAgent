"""Extension seam for domain-specific experiment evaluation."""
from __future__ import annotations

from typing import Protocol, Tuple, runtime_checkable

from .contracts import (
    ExecutionEvidence, MetricPolicy, NamedSignal, OracleSpec, SchemaError,
    StageSpec, TaskSpec, _identifier,
)


@runtime_checkable
class DomainProfile(Protocol):
    """A domain adapter that translates tasks and derives domain metrics."""
    profile_id: str

    def validate_task(self, raw: object) -> TaskSpec: ...
    def build_oracles(self, task: TaskSpec) -> Tuple[OracleSpec, ...]: ...
    def evaluation_stages(self) -> Tuple[StageSpec, ...]: ...
    def derive_domain_signals(self, evidence: ExecutionEvidence) -> Tuple[NamedSignal, ...]: ...
    def metric_policy(self) -> MetricPolicy: ...


class ProfileRegistry:
    """Strictly register and resolve domain profiles by portable logical ID."""
    def __init__(self) -> None:
        self._profiles: dict[str, DomainProfile] = {}

    def register(self, profile: DomainProfile) -> None:
        if not isinstance(profile, DomainProfile):
            raise SchemaError("profile does not satisfy DomainProfile")
        profile_id = _identifier(profile.profile_id, "profile_id")
        if profile_id in self._profiles:
            raise SchemaError(f"duplicate profile id: {profile_id}")
        self._profiles[profile_id] = profile

    def resolve(self, profile_id: str) -> DomainProfile:
        profile_id = _identifier(profile_id, "profile_id")
        try:
            return self._profiles[profile_id]
        except KeyError as exc:
            raise SchemaError(f"unknown profile id: {profile_id}") from exc
