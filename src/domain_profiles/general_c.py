"""Profile adapter for the repository's legacy general-C benchmark tasks."""
from __future__ import annotations

from typing import Tuple

from experiment_kernel import (
    ExecutionEvidence, MetricPolicy, MetricSpec, NamedSignal, OracleSpec, SchemaError, StageSpec,
    StageStatus, TaskSpec,
)
from task_schema import validate_task as validate_legacy_task


class GeneralCProfile:
    profile_id = "general_c/v1"

    def validate_task(self, raw: object) -> TaskSpec:
        validate_legacy_task(raw)
        # TaskSpec freezes JSON data, so the legacy task remains untouched.
        return TaskSpec(1, raw["id"], {
            "domain_profile": self.profile_id,
            "domain_payload": {"schema_version": 1, "legacy_task": raw},
        })

    def build_oracles(self, task: TaskSpec) -> Tuple[OracleSpec, ...]:
        return (OracleSpec(1, "functional"),)

    def evaluation_stages(self) -> Tuple[StageSpec, ...]:
        return (StageSpec(1, "compile"), StageSpec(1, "functional"))

    def derive_domain_signals(self, evidence: ExecutionEvidence) -> Tuple[NamedSignal, ...]:
        by_stage = {stage.stage: stage for stage in evidence.stages}
        compiled = by_stage.get("compile", None)
        functional_stage = by_stage.get("functional")
        if functional_stage is None:
            raise SchemaError("general_c functional evidence is required")
        payload = functional_stage.payload
        if set(payload) != {"passed_tests", "total_tests"}:
            raise SchemaError("general_c functional payload must contain passed_tests and total_tests")
        passed_tests = payload["passed_tests"]
        total_tests = payload["total_tests"]
        if (
            not isinstance(passed_tests, int) or isinstance(passed_tests, bool)
            or not isinstance(total_tests, int) or isinstance(total_tests, bool)
            or total_tests < 1 or passed_tests < 0 or passed_tests > total_tests
        ):
            raise SchemaError("general_c functional test counts are invalid")
        compiled = compiled is not None and compiled.status is StageStatus.PASS
        functional = functional_stage.status is StageStatus.PASS
        return (
            NamedSignal(1, "general_c/Compile@1", float(compiled)),
            NamedSignal(1, "general_c/Functional@1", float(functional)),
            NamedSignal(1, "general_c/TestPassRate", passed_tests / total_tests),
            NamedSignal(1, "general_c/passed_tests", passed_tests),
            NamedSignal(1, "general_c/total_tests", total_tests),
        )

    def metric_policy(self) -> MetricPolicy:
        return MetricPolicy(1, (
            MetricSpec(1, "general_c/Compile@1", "task_average"),
            MetricSpec(1, "general_c/Functional@1", "task_average"),
            MetricSpec(1, "general_c/TestPassRate", "pooled_ratio", "general_c/passed_tests", "general_c/total_tests"),
        ))
