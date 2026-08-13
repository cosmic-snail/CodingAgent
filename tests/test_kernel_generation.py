"""Portable generation adapter tests using an in-memory fake target."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.contracts import TaskSpec
from experiment_kernel.generation import build_generation_request, generate_candidates


def task():
    return TaskSpec(1, "task-1", {"description": "return x", "signature": "int f(int x);"})


def plan():
    return {"system_prompt": "Write C only.", "model": "fake-model", "sampling": {"temperature": 0.0}}


class FakeGenerationTarget:
    def __init__(self, raw):
        self.raw = raw
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        return self.raw


class KernelGenerationTests(unittest.TestCase):
    def test_request_has_exact_device_neutral_fields(self):
        request = build_generation_request(task(), plan(), seed=20260812)
        self.assertEqual(set(request), {"task", "messages", "model", "sampling", "seed"})
        self.assertEqual(request["seed"], 20260812)
        self.assertNotIn("endpoint", request)
        self.assertNotIn("host", repr(request))

    def test_one_fixed_seed_request_retains_raw_and_source_hashes(self):
        raw = {"choices": [{"message": {"content": "```c\nint f(int x) { return x; }\n```"}}]}
        target = FakeGenerationTarget(raw)
        candidates = generate_candidates(target, task(), plan(), (7, 8))
        self.assertEqual(len(target.requests), 2)
        self.assertTrue(all(request["sampling"]["n"] == 1 for request in target.requests))
        self.assertEqual(candidates[0].content_identities["raw_response"], candidates[1].content_identities["raw_response"])
        self.assertIn("source/code.c", candidates[0].content_identities)

    def test_source_extraction_does_not_mutate_frozen_source_bytes(self):
        raw = {"choices": [{"message": {"content": "```c\nint f(void) { return 1; }\n```"}}]}
        candidate = generate_candidates(FakeGenerationTarget(raw), task(), plan(), (1,))[0]
        source = b"int f(void) { return 1; }"
        self.assertEqual(candidate.content_identities["source/code.c"], "sha256:" + __import__("hashlib").sha256(source).hexdigest())
