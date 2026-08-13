"""Portable generation adapter tests using an in-memory fake target."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.artifacts import ArtifactStore
from experiment_kernel.contracts import SchemaError, TaskSpec
from experiment_kernel.generation import GenerationExtractionError, build_generation_request, generate_candidates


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
        self.assertEqual(set(request), {"task", "messages", "model", "sampling", "seed", "checkpoint_digest", "task_release", "split"})
        self.assertIsNone(request["checkpoint_digest"])
        self.assertIsNone(request["task_release"]); self.assertIsNone(request["split"])
        self.assertEqual(request["seed"], 20260812)
        self.assertNotIn("endpoint", request)
        self.assertNotIn("host", repr(request))

    def test_checkpoint_digest_is_a_valid_identity_bearing_request_field(self):
        first = build_generation_request(task(), plan(), 1, checkpoint_digest="sha256:" + "a" * 64)
        second = build_generation_request(task(), plan(), 1, checkpoint_digest="sha256:" + "b" * 64)
        self.assertNotEqual(__import__("experiment_kernel").canonical_digest(first), __import__("experiment_kernel").canonical_digest(second))
        with self.assertRaises(SchemaError): build_generation_request(task(), plan(), 1, checkpoint_digest="bad")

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

    def test_invalid_plan_is_rejected_before_target_is_called(self):
        target = FakeGenerationTarget("unused")
        for invalid in (
            {**plan(), "sampling": {"endpoint": "https://bad.example"}},
            {**plan(), "sampling": {"not_supported": 1}},
            {**plan(), "sampling": {"n": 2}},
            {**plan(), "model": "/private/model"},
            {**plan(), "model": "https://provider.example/model"},
            {**plan(), "system_prompt": "C:\\private\\prompt"},
            {**plan(), "task_revision": "/private/revision"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(SchemaError):
                generate_candidates(target, task(), invalid, (1,))
        self.assertEqual(target.requests, [])

    def test_artifact_store_retains_raw_before_source_extraction(self):
        raw = {"choices": [{"message": {"content": "```c\nint f(void) {}\n```"}}]}
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve() / "artifacts")
            generated = generate_candidates(FakeGenerationTarget(raw), task(), plan(), (1,), store=store)[0]
            self.assertEqual(store.read_bytes(generated.raw_response), __import__("json").dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
            self.assertEqual(generated.raw_response.digest, generated.candidate.content_identities["raw_response"])

    def test_extraction_failure_keeps_raw_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve() / "artifacts")
            with self.assertRaises(GenerationExtractionError) as raised:
                generate_candidates(FakeGenerationTarget({"choices": []}), task(), plan(), (1,), store=store)
            self.assertEqual(store.read_bytes(raised.exception.raw_response), b'{"choices":[]}')
