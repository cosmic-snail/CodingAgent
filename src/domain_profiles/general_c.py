"""Profile adapter for the repository's legacy general-C benchmark tasks."""
from __future__ import annotations

from typing import Tuple

from experiment_kernel import (
    ExecutionEvidence, MetricPolicy, NamedSignal, OracleSpec, StageSpec,
    StageStatus, TaskSpec,
)
from task_schema import validate_task as validate_legacy_task


class GeneralCProfile:
    profile_id = "general_c"

    def validate_task(self, raw: object) -> TaskSpec:
        validate_legacy_task(raw)
        # TaskSpec freezes JSON data, so the legacy task remains untouched.
        return TaskSpec(1, raw["id"], {
            "profile_id": self.profile_id,
            "domain_payload": raw,
        })

    def build_oracles(self, task: TaskSpec) -> Tuple[OracleSpec, ...]:
        return (OracleSpec(1, "functional"),)

    def evaluation_stages(self) -> Tuple[StageSpec, ...]:
        return (StageSpec(1, "compile"), StageSpec(1, "functional"))

    def derive_domain_signals(self, evidence: ExecutionEvidence) -> Tuple[NamedSignal, ...]:
        by_stage = {stage.stage: stage.status for stage in evidence.stages}
        compiled = by_stage.get("compile") is StageStatus.PASS
        functional = by_stage.get("functional") is StageStatus.PASS
        return (
            NamedSignal(1, "general_c/Compile@1", float(compiled)),
            NamedSignal(1, "general_c/Functional@1", float(functional)),
            NamedSignal(1, "general_c/TestPassRate", float(functional)),
        )

    def metric_policy(self) -> MetricPolicy:
        return MetricPolicy(1, (
            "general_c/Compile@1", "general_c/Functional@1", "general_c/TestPassRate",
        ))
