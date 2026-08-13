"""Explicit, fail-closed lifecycle for portable experiment runs.

This deliberately coordinates the existing narrow adapters; it is not a DAG
engine.  Runtime targets are re-bound before every provider boundary so a
prepared run cannot silently continue after its capability/deployment changes.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Sequence

from .canonical import canonical_digest
from .contracts import CapabilityError, InfrastructureError, OracleError, SchemaError, SignalVector, StageStatus
from .evaluation import evaluate_candidate
from .generation import GeneratedCandidate, generate_candidates
from .training import TrainingRequest, build_checkpoint_evaluation, submit_training


class LifecyclePhase(str, Enum):
    VALIDATE = "VALIDATE"
    PREPARE = "PREPARE"
    GENERATE = "GENERATE"
    EVALUATE = "EVALUATE"
    TRAIN = "TRAIN"
    INFER_EVALUATE = "INFER_EVALUATE"
    AGGREGATE = "AGGREGATE"
    PUBLISH = "PUBLISH"


class TransitionError(RuntimeError):
    """The caller attempted a lifecycle transition out of order."""


@dataclass(frozen=True)
class OrchestrationResult:
    run_id: str
    phase: LifecyclePhase
    status: str
    manifest: Mapping[str, Any]


_NEXT = {
    None: LifecyclePhase.VALIDATE, LifecyclePhase.VALIDATE: LifecyclePhase.PREPARE,
    LifecyclePhase.PREPARE: LifecyclePhase.GENERATE, LifecyclePhase.GENERATE: LifecyclePhase.EVALUATE,
    LifecyclePhase.EVALUATE: LifecyclePhase.TRAIN, LifecyclePhase.TRAIN: LifecyclePhase.INFER_EVALUATE,
    LifecyclePhase.INFER_EVALUATE: LifecyclePhase.AGGREGATE, LifecyclePhase.AGGREGATE: LifecyclePhase.PUBLISH,
}


def _binding_identity(binding: Any) -> dict[str, Any]:
    caps = binding.capabilities
    return {"role": binding.role, "target_id": binding.target_id, "kind": binding.kind,
            "endpoint": binding.endpoint, "options": dict(binding.options),
            "capabilities": {"os": caps.os, "features": sorted(caps.features), "revision": caps.revision,
                             "observed_revision": caps.observed_revision},
            "deployment_digest": binding.bundle.digest, "receipt_digest": binding.receipt.bundle_digest}


class ExperimentOrchestrator:
    """Run one sealed portable experiment using injected runtime dependencies."""
    def __init__(self, profile_registry: Any, target_registry: Any, inventory: Any, artifact_store: Any,
                 ledger: Any, clock: Any, publisher: Any) -> None:
        self.profile_registry, self.target_registry, self.inventory = profile_registry, target_registry, inventory
        self.artifact_store, self.ledger, self.clock, self.publisher = artifact_store, ledger, clock, publisher
        self._phase: LifecyclePhase | None = None
        self._results: dict[str, OrchestrationResult] = {}

    @property
    def phase(self) -> LifecyclePhase | None:
        return self._phase

    def transition(self, phase: LifecyclePhase) -> None:
        if not isinstance(phase, LifecyclePhase) or _NEXT.get(self._phase) is not phase:
            raise TransitionError("invalid lifecycle transition")
        self._phase = phase

    def _verify_bindings(self, spec: Any, sealed: Mapping[str, str]) -> Any:
        bindings = self.target_registry.preflight(spec)
        current = {role: canonical_digest(_binding_identity(binding)) for role, binding in
                   (("generation", bindings.generation), ("evaluation", bindings.evaluation), ("training", bindings.training))
                   if binding is not None}
        if current != dict(sealed):
            raise CapabilityError("target capability or deployment drifted after preparation")
        return bindings

    def _put_json(self, value: Any) -> str:
        return self.artifact_store.put_bytes(json.dumps(value, sort_keys=True, separators=(",", ":")).encode(), "application/json").digest

    def _run_job(self, run_id: str, stage: str, input_value: Any, action: Any, retries: int, attempts: list[dict[str, Any]]) -> Any:
        for number in range(retries + 1):
            # Each sealed retry is a distinct immutable ledger job; an
            # infrastructure-incomplete attempt must never be rewritten.
            self.ledger.add_job(run_id, stage, canonical_digest({"input": input_value, "retry": number}))
            claim = self.ledger.claim("orchestrator", float(self.clock()), 60)
            if claim is None:
                raise TransitionError("sealed job was not claimable")
            try:
                result = action()
            except InfrastructureError:
                self.ledger.mark_incomplete(claim.attempt_id)
                attempts.append({"stage": stage, "attempts": number + 1, "excluded_infrastructure_failures": number + 1})
                if number == retries:
                    return None
                continue
            stored = result.candidate.to_dict() if isinstance(result, GeneratedCandidate) else (result.to_dict() if hasattr(result, "to_dict") else result)
            digest = self._put_json(stored)
            self.ledger.complete(claim.attempt_id, digest)
            attempts.append({"stage": stage, "attempts": number + 1, "excluded_infrastructure_failures": number})
            return result
        return None

    def run(self, spec: Any, raw_task: object, generation_plan: Mapping[str, Any], seeds: Sequence[Any],
            oracle_bundle: Mapping[str, Any], *, trainer: Any = None, reward_policy: Any = None,
            run_id: str | None = None, retries: int = 0) -> OrchestrationResult:
        if not isinstance(retries, int) or retries < 0:
            raise SchemaError("retries must be a non-negative integer")
        run_id = run_id or getattr(spec, "experiment_id", None)
        if not isinstance(run_id, str) or not run_id:
            raise SchemaError("run_id is required")
        if run_id in self._results:
            return self._results[run_id]
        self._phase = None
        self.transition(LifecyclePhase.VALIDATE)
        profile = self.profile_registry.resolve(spec.domain_profile)
        task = profile.validate_task(raw_task)
        if not seeds:
            raise SchemaError("at least one generation seed is required")
        self.transition(LifecyclePhase.PREPARE)
        bindings = self.target_registry.preflight(spec)
        sealed = {role: canonical_digest(_binding_identity(binding)) for role, binding in
                  (("generation", bindings.generation), ("evaluation", bindings.evaluation), ("training", bindings.training)) if binding is not None}
        sealed_data = {"spec": canonical_digest(spec.to_dict()), "task": canonical_digest(task.to_dict()),
                       "plan": canonical_digest(generation_plan), "targets": sealed}
        self._put_json(sealed_data)
        attempts: list[dict[str, Any]] = []
        candidates, evidences, signals = [], [], []
        self.transition(LifecyclePhase.GENERATE)
        for seed in seeds:
            self._verify_bindings(spec, sealed)
            generated = self._run_job(run_id, "generate", {"sealed": sealed_data, "seed": seed},
                lambda: generate_candidates(self.target_registry.resolve(bindings.generation.target_id), task, generation_plan, (seed,), store=self.artifact_store)[0], retries, attempts)
            if generated is None:
                return self._incomplete(run_id, attempts, sealed_data)
            candidates.append(generated.candidate if isinstance(generated, GeneratedCandidate) else generated)
        self.transition(LifecyclePhase.EVALUATE)
        for candidate in candidates:
            def evaluate():
                self._verify_bindings(spec, sealed)
                evidence = evaluate_candidate(self.target_registry.resolve(bindings.evaluation.target_id), candidate, oracle_bundle)
                if any(stage.status is StageStatus.ORACLE_ERROR for stage in evidence.stages):
                    raise OracleError("evaluation oracle error")
                if any(stage.status is StageStatus.INFRASTRUCTURE_ERROR for stage in evidence.stages):
                    raise InfrastructureError("evaluation infrastructure error")
                return evidence
            evidence = self._run_job(run_id, "evaluate", {"candidate": candidate.candidate_id, "sealed": sealed_data}, evaluate, retries, attempts)
            if evidence is None:
                return self._incomplete(run_id, attempts, sealed_data)
            evidences.append(evidence)
            signals.append(SignalVector(1, profile.derive_domain_signals(evidence)))
        training_result, checkpoint_evaluation = None, None
        self.transition(LifecyclePhase.TRAIN)
        if spec.training_plan is not None:
            if trainer is None or reward_policy is None:
                raise SchemaError("enabled training requires trainer and reward_policy")
            self._verify_bindings(spec, sealed)
            request = TrainingRequest(1, spec.training_plan, tuple(reward_policy.score(vector) for vector in signals))
            training_result = submit_training(spec, self.target_registry, trainer, request)
        self.transition(LifecyclePhase.INFER_EVALUATE)
        if training_result is not None:
            self._verify_bindings(spec, sealed)
            checkpoint_evaluation = build_checkpoint_evaluation(training_result.checkpoint, "held_out")
        self.transition(LifecyclePhase.AGGREGATE)
        artifact_digests = [self._put_json(evidence.to_dict()) for evidence in evidences]
        manifest = {"sealed": sealed_data, "phase": LifecyclePhase.PUBLISH.value, "task": task.to_dict(),
                    "candidates": [candidate.to_dict() for candidate in candidates], "evidence": [item.to_dict() for item in evidences],
                    "signals": [item.to_dict() for item in signals], "signal_derivation_versions": [profile.profile_id],
                    "attempts": attempts, "artifact_digests": artifact_digests,
                    "training": None if training_result is None else training_result.to_dict(),
                    "checkpoint_evaluation": checkpoint_evaluation}
        manifest_digest = self._put_json(manifest)
        self.transition(LifecyclePhase.PUBLISH)
        self._verify_bindings(spec, sealed)
        publication = self.ledger.add_job(run_id, "publish", manifest_digest)
        claim = self.ledger.claim("orchestrator", float(self.clock()), 60)
        if claim is None: raise TransitionError("publication was not claimable")
        self.ledger.complete(claim.attempt_id, manifest_digest)
        if self.ledger.publish(publication, manifest_digest):
            self.publisher.publish(run_id, manifest)
        result = OrchestrationResult(run_id, LifecyclePhase.PUBLISH, "succeeded", manifest)
        self._results[run_id] = result
        return result

    def _incomplete(self, run_id: str, attempts: list[dict[str, Any]], sealed: Mapping[str, Any]) -> OrchestrationResult:
        manifest = {"sealed": sealed, "attempts": attempts, "artifact_digests": [], "training": None}
        result = OrchestrationResult(run_id, self._phase or LifecyclePhase.EVALUATE, "incomplete", manifest)
        self._results[run_id] = result
        return result
