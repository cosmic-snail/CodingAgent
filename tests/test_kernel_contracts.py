"""Contract tests for the portable experiment kernel."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel import (  # noqa: E402
    Candidate,
    CheckpointArtifact,
    ExecutionEvidence,
    NamedSignal,
    MetricPolicy,
    MetricSpec,
    OracleSpec,
    SchemaError,
    SignalVector,
    StageResult,
    StageSpec,
    StageStatus,
    TaskSpec,
    RunManifest,
    canonical_bytes,
    canonical_digest,
    canonical_json,
    sha256_digest,
)


class CanonicalTests(unittest.TestCase):
    def test_canonical_json_is_stable_compact_and_newline_terminated(self):
        self.assertEqual(canonical_json({"z": 1, "a": "π"}), '{"a":"π","z":1}\n')
        self.assertEqual(sha256_digest({"z": 1, "a": "π"})[:7], "sha256:")
        self.assertEqual(canonical_bytes({"a": 1}), b'{"a":1}\n')
        self.assertEqual(canonical_digest({"a": 1}), sha256_digest({"a": 1}))


class ContractTests(unittest.TestCase):
    def test_candidate_identity_excludes_host_metadata(self):
        first = Candidate(
            schema_version=1, task_id="task-1", model="model", prompt="go",
            sampling={"temperature": 0}, seed=7, content_identities={"source": "sha256:" + "a" * 64},
        )
        second = Candidate.from_dict(first.to_dict())
        self.assertEqual(first.identity, second.identity)
        self.assertNotIn("host", first.to_dict())
        with self.assertRaises(SchemaError):
            Candidate.from_dict({**first.to_dict(), "host": "machine"})

    def test_candidate_identity_is_deterministic_for_portable_content_inputs(self):
        fields = dict(
            task_id="task-1", model="model", prompt="go", sampling={"temperature": 0},
            seed=7, content_identities={"source": "sha256:" + "a" * 64},
        )
        self.assertEqual(Candidate(schema_version=1, **fields).identity, Candidate(schema_version=1, **fields).identity)

    def test_contracts_are_immutable_and_reject_unknown_or_non_json_values(self):
        candidate = Candidate(1, "task-1", "model", "go", {"temperature": 0}, 7, {})
        with self.assertRaises((AttributeError, TypeError)):
            candidate.task_id = "other"
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {"x": object()}, 7, {})

    def test_candidate_rejects_nested_deployment_metadata_and_unsafe_content_keys(self):
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {"outer": {"host": "machine"}}, 7, {})
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {}, 7, {"/tmp/source": "sha256:" + "a" * 64})
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {}, 7, {"user": "sha256:" + "a" * 64})

    def test_versioned_contracts_reject_non_v1_versions(self):
        with self.assertRaises(SchemaError):
            Candidate(2, "task-1", "model", "go", {}, 7, {})
        with self.assertRaises(SchemaError):
            NamedSignal(2, "score", 1)

    def test_candidate_rejects_nonportable_seed_data(self):
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {}, {"nested": {"host": "machine"}}, {})
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {}, ["/private/tmp"], {})

    def test_candidate_rejects_windows_and_unc_paths_in_identity_inputs(self):
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {"workdir": r"C:\\Users\\alice\\repo"}, 7, {})
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", "go", {}, [r"\\\\server\\share"], {})

    def test_candidate_model_and_prompt_reject_deployment_paths(self):
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "/Users/alice/model", "go", {}, 7, {})
        with self.assertRaises(SchemaError):
            Candidate(1, "task-1", "model", r"C:\\Users\\alice\\prompt", {}, 7, {})

    def test_candidate_sampling_rejects_deployment_metadata_and_drive_relative_paths(self):
        for sampling in (
            {"hostname": "machine"}, {"host_name": "machine"}, {"endpoint": "https://service"},
            {"url": "https://service"}, {"cwd": "C:private"}, {"unknown": 1},
        ):
            with self.subTest(sampling=sampling), self.assertRaises(SchemaError):
                Candidate(1, "task-1", "model", "go", sampling, 7, {})

    def test_manifest_rejects_cross_task_and_cross_candidate_evidence(self):
        candidate = Candidate(1, "task-1", "model", "go", {}, 7, {})
        task = TaskSpec(1, "task-1", {})
        signal = SignalVector(1, ())
        cross_task = TaskSpec(1, "task-2", {})
        evidence = ExecutionEvidence(1, candidate.candidate_id, ())
        with self.assertRaises(SchemaError):
            RunManifest(1, cross_task, candidate, evidence, signal, ())
        other = Candidate(1, "task-2", "model", "go", {}, 7, {})
        with self.assertRaises(SchemaError):
            RunManifest(1, task, candidate, ExecutionEvidence(1, other.candidate_id, ()), signal, ())

    def test_candidate_create_is_deterministic_and_round_trippable(self):
        first = Candidate.create(
            "task-1", "rev-1", "model", "sha256:" + "b" * 64, {"temperature": 0}, 7,
            b"response", {"source/main.c": b"int main(void) {}"},
        )
        second = Candidate.create(
            "task-1", "rev-1", "model", "sha256:" + "b" * 64, {"temperature": 0}, 7,
            b"response", {"source/main.c": b"int main(void) {}"},
        )
        self.assertEqual(first.candidate_id, second.candidate_id)
        self.assertEqual(first, Candidate.from_dict(first.to_dict()))
        with self.assertRaises(SchemaError):
            Candidate.create("task-1", "rev-1", "model", "sha256:" + "b" * 64, {}, 7, b"x", {"/tmp/x": b"x"})
        with self.assertRaises(SchemaError):
            Candidate.create("task-1", "rev-1", "model", "sha256:" + "b" * 64, {}, 7, b"x", {"host": b"x"})

    def test_named_signal_is_schema_versioned_and_strictly_round_trips(self):
        signal = NamedSignal(1, "score", 0.9)
        self.assertEqual(signal, NamedSignal.from_dict(signal.to_dict()))
        self.assertEqual(signal.to_dict()["schema_version"], 1)
        with self.assertRaises(SchemaError):
            NamedSignal.from_dict({"name": "score", "value": 0.9})

    def test_stage_failures_are_candidate_failures_but_infrastructure_errors_are_not(self):
        failure = StageResult(1, "compile", StageStatus.FAIL, None)
        infrastructure = StageResult(1, "compile", StageStatus.INFRASTRUCTURE_ERROR, "offline")
        self.assertTrue(failure.is_candidate_failure)
        self.assertFalse(infrastructure.is_candidate_failure)

    def test_stage_result_payload_is_versioned_json_and_round_trips(self):
        result = StageResult(1, "functional", StageStatus.FAIL, "three failed", {"passed_tests": 3, "total_tests": 4})
        self.assertEqual(result, StageResult.from_dict(result.to_dict()))
        self.assertEqual(result.payload["passed_tests"], 3)
        with self.assertRaises(SchemaError):
            StageResult(1, "functional", StageStatus.FAIL, payload={"count": object()})

    def test_v1_evidence_and_manifest_without_payload_remain_readable(self):
        candidate = Candidate(1, "task-1", "model", "go", {}, 7, {})
        legacy_evidence = {
            "schema_version": 1,
            "candidate_id": candidate.candidate_id,
            "stages": [{"schema_version": 1, "stage": "compile", "status": "pass", "detail": None}],
        }
        evidence = ExecutionEvidence.from_dict(legacy_evidence)
        self.assertEqual(evidence.stages[0].payload, {})
        self.assertEqual(evidence.to_dict()["stages"][0]["payload"], {})

        manifest = RunManifest(1, TaskSpec(1, "task-1", {}), candidate, evidence, SignalVector(1, ()), ())
        legacy_manifest = manifest.to_dict()
        del legacy_manifest["evidence"]["stages"][0]["payload"]
        self.assertEqual(RunManifest.from_dict(legacy_manifest), manifest)

    def test_profile_contract_values_are_versioned_and_round_trip(self):
        oracle = OracleSpec(1, "functional")
        stage = StageSpec(1, "functional")
        task_average = MetricSpec(1, "general_c/Functional@1", "task_average")
        pooled_ratio = MetricSpec(1, "general_c/TestPassRate", "pooled_ratio", "general_c/passed_tests", "general_c/total_tests")
        policy = MetricPolicy(1, (task_average, pooled_ratio))
        self.assertEqual(oracle, OracleSpec.from_dict(oracle.to_dict()))
        self.assertEqual(stage, StageSpec.from_dict(stage.to_dict()))
        self.assertEqual(policy, MetricPolicy.from_dict(policy.to_dict()))
        with self.assertRaises(SchemaError):
            MetricSpec(1, "ratio", "pooled_ratio")

    def test_checkpoint_rejects_unsafe_paths_and_bad_digests(self):
        with self.assertRaises(SchemaError):
            CheckpointArtifact(1, "result", "../result.json", "sha256:" + "a" * 64)
        with self.assertRaises(SchemaError):
            CheckpointArtifact(1, "result", "result.json", "md5:bad")


if __name__ == "__main__":
    unittest.main()
