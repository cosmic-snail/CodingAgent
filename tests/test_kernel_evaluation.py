"""Portable evaluation adapter tests using in-memory fake targets."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.contracts import Candidate, SchemaError, StageStatus
from experiment_kernel.evaluation import build_evaluation_request, evaluate_candidate


def candidate():
    return Candidate.create("task-1", "rev-1", "model", "sha256:" + "a" * 64, {}, 1, b"raw", {"code.c": b"int f(void){}"})


def oracle_bundle():
    return {"oracle": "sha256:" + "b" * 64, "limits": "sha256:" + "c" * 64}


class FakeEvaluationTarget:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.requests = response, error, []

    def evaluate(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.response


class KernelEvaluationTests(unittest.TestCase):
    def test_request_contains_only_logical_identities(self):
        request = build_evaluation_request(candidate(), oracle_bundle())
        self.assertEqual(set(request), {"candidate_id", "artifacts", "oracles", "limits", "request_digest"})
        self.assertNotIn("source", request)

    def test_transport_failure_is_infrastructure_not_model_failure(self):
        result = evaluate_candidate(FakeEvaluationTarget(error=TimeoutError("lost")), candidate(), oracle_bundle())
        self.assertEqual(result.stages[0].status, StageStatus.INFRASTRUCTURE_ERROR)
        self.assertFalse(result.stages[0].is_candidate_failure)

    def test_rejects_response_with_mismatched_request_digest(self):
        response = {"request_digest": "sha256:" + "d" * 64, "candidate_id": candidate().candidate_id, "stages": []}
        with self.assertRaises(SchemaError):
            evaluate_candidate(FakeEvaluationTarget(response), candidate(), oracle_bundle())

    def test_same_logical_response_has_same_evidence_identity_and_preserves_hashes(self):
        request = build_evaluation_request(candidate(), oracle_bundle())
        stage = {"schema_version": 1, "stage": "functional", "status": "pass", "detail": None,
                 "payload": {"stdout": "sha256:" + "e" * 64, "stderr": "sha256:" + "f" * 64, "artifact": "sha256:" + "0" * 64}}
        response = {"request_digest": request["request_digest"], "candidate_id": candidate().candidate_id, "stages": [stage]}
        first = evaluate_candidate(FakeEvaluationTarget(response), candidate(), oracle_bundle())
        second = evaluate_candidate(FakeEvaluationTarget(response), candidate(), oracle_bundle())
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(first.stages[0].payload["stdout"], stage["payload"]["stdout"])
