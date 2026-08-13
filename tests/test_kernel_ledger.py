"""Tests for the transactional experiment job ledger."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.ledger import JobLedger, LedgerConflictError  # noqa: E402

DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64


class JobLedgerTests(unittest.TestCase):
    def make_ledger(self, directory): return JobLedger(Path(directory) / "ledger.sqlite")

    def test_claim_complete_and_publish_once(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = self.make_ledger(directory)
            job_id = ledger.add_job("run-1", "evaluate", DIGEST_A)
            claim = ledger.claim("worker-1", now=10, lease_seconds=20)
            self.assertEqual(claim.job_id, job_id)
            ledger.complete(claim.attempt_id, DIGEST_B)
            self.assertTrue(ledger.publish(job_id, DIGEST_B))
            self.assertFalse(ledger.publish(job_id, DIGEST_B))
            with self.assertRaises(LedgerConflictError): ledger.publish(job_id, DIGEST_A)
            with self.assertRaises(LedgerConflictError): ledger.complete(claim.attempt_id, DIGEST_A)

    def test_two_connections_claim_only_one_job_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite"
            first, second = JobLedger(path), JobLedger(path)
            first.add_job("run-1", "stage", DIGEST_A)
            barrier, results, errors = threading.Barrier(2), [], []
            def claim(ledger, worker):
                try:
                    barrier.wait()
                    results.append(ledger.claim(worker, now=10, lease_seconds=20))
                except Exception as error:
                    errors.append(error)
            threads = [threading.Thread(target=claim, args=(first, "one")), threading.Thread(target=claim, args=(second, "two"))]
            for thread in threads: thread.start()
            for thread in threads: thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(sum(result is not None for result in results), 1)
            self.assertEqual(sum(result is None for result in results), 1)

    def test_expired_lease_creates_next_attempt_for_same_job(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = self.make_ledger(directory)
            job_id = ledger.add_job("run-1", "stage", DIGEST_A)
            first = ledger.claim("one", now=10, lease_seconds=5)
            second = ledger.claim("two", now=16, lease_seconds=5)
            self.assertEqual(second.job_id, job_id)
            self.assertNotEqual(second.attempt_id, first.attempt_id)
            self.assertEqual(second.attempt_number, 2)

    def test_fail_and_incomplete_return_job_to_terminal_state(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = self.make_ledger(directory)
            ledger.add_job("run-1", "stage", DIGEST_A)
            failed = ledger.claim("one", now=1, lease_seconds=10)
            ledger.fail(failed.attempt_id)
            self.assertEqual(ledger.job_state(failed.job_id), "failed")
            job_id = ledger.add_job("run-1", "other", DIGEST_B)
            incomplete = ledger.claim("one", now=1, lease_seconds=10)
            ledger.mark_incomplete(incomplete.attempt_id)
            self.assertEqual(ledger.job_state(job_id), "incomplete")

    def test_identity_is_unique_and_values_are_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = self.make_ledger(directory)
            job_id = ledger.add_job("run-1", "stage", DIGEST_A)
            self.assertEqual(ledger.add_job("run-1", "stage", DIGEST_A), job_id)
            with self.assertRaises(ValueError): ledger.add_job("../run", "stage", DIGEST_A)
            with self.assertRaises(ValueError): ledger.add_job("run", "stage", "not-a-digest")


if __name__ == "__main__": unittest.main()
