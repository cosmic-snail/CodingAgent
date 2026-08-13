"""Portable experiment kernel public API."""
from .canonical import canonical_bytes, canonical_digest, canonical_json, sha256_digest
from .contracts import (
    Candidate, CapabilityError, CheckpointArtifact, ExecutionEvidence,
    InfrastructureError, NamedSignal, OracleError, RunManifest, SchemaError,
    MetricPolicy, MetricSpec, OracleSpec, SignalVector, StageResult, StageSpec, StageStatus, TaskSpec,
)
from .generation import GeneratedCandidate, GenerationExtractionError, build_generation_request, generate_candidates
from .evaluation import build_evaluation_request, evaluate_candidate
from .training import (
    AlternateFakeTrainerAdapter, FakeTrainerAdapter, FunctionalGatePolicy, RewardPolicy,
    RewardRecord, TrainerAdapter, TrainingRequest, TrainingResult,
    build_checkpoint_evaluation, submit_training,
)
from .orchestrator import ExperimentOrchestrator, LifecyclePhase, OrchestrationResult, Publisher, PublisherReceipt, TransitionError

__all__ = [
    "canonical_bytes", "canonical_digest", "canonical_json", "sha256_digest", "SchemaError", "CapabilityError", "OracleError",
    "InfrastructureError", "StageStatus", "TaskSpec", "OracleSpec", "StageSpec", "MetricSpec", "MetricPolicy", "Candidate", "StageResult",
    "ExecutionEvidence", "NamedSignal", "SignalVector", "CheckpointArtifact", "RunManifest",
    "GeneratedCandidate", "GenerationExtractionError", "build_generation_request", "generate_candidates", "build_evaluation_request", "evaluate_candidate",
    "RewardPolicy", "FunctionalGatePolicy", "RewardRecord", "TrainingRequest", "TrainingResult", "TrainerAdapter", "FakeTrainerAdapter", "AlternateFakeTrainerAdapter",
    "submit_training", "build_checkpoint_evaluation",
    "ExperimentOrchestrator", "LifecyclePhase", "OrchestrationResult", "Publisher", "PublisherReceipt", "TransitionError",
]
