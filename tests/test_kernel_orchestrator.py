"""End-to-end lifecycle tests using only in-memory execution fakes."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.artifacts import ArtifactStore
from experiment_kernel.contracts import CapabilityError, OracleError, SchemaError, StageStatus
from experiment_kernel.ledger import JobLedger
from experiment_kernel.orchestrator import ExperimentOrchestrator, LifecyclePhase, PublisherReceipt, TransitionError
from experiment_kernel.profiles import ProfileRegistry
from experiment_kernel.spec import ExperimentSpec, SplitBindings, TargetBindings
from experiment_kernel.targets import (
    CapabilityManifest, CapabilityRequirement, DeploymentBundle, DeploymentReceipt,
    HealthReport, TargetRegistry,
)
from experiment_kernel.training import FakeTrainerAdapter, FunctionalGatePolicy
from experiment_kernel.canonical import canonical_digest
from experiment_kernel.contracts import TaskSpec


D = lambda char: "sha256:" + char * 64


class Profile:
    profile_id = "fake/v1"
    def validate_task(self, raw):
        from experiment_kernel.contracts import TaskSpec
        return TaskSpec(1, raw["id"], {"description": raw["description"], "signature": raw["signature"]})
    def build_oracles(self, task):
        return ()
    def evaluation_stages(self): return ()
    def derive_domain_signals(self, evidence):
        from experiment_kernel.contracts import NamedSignal
        return (NamedSignal(1, "fake/functional", True), NamedSignal(1, "fake/score", 1.0))
    def metric_policy(self):
        from experiment_kernel.contracts import MetricPolicy, MetricSpec
        return MetricPolicy(1, (MetricSpec(1, "fake/score", "task_average"),))


class Target:
    def __init__(self, target_id, kind, response=None):
        self.target_id, self.target_kind = target_id, kind
        self.endpoint, self.options = "https://fake.example", {}
        self.bundle = DeploymentBundle(D("a" if kind == "generation" else "b" if kind == "evaluation" else "c"))
        self.capability = CapabilityManifest("linux", frozenset({"verified_no_network"}), "v1")
        self.response, self.calls, self.requests = response, [], []
    def capabilities(self): return self.capability
    def health(self): return HealthReport(True, "https", "v1")
    def prepare(self, bundle): return DeploymentReceipt(bundle.digest)
    def generate(self, request):
        self.calls.append("generate")
        self.requests.append(request)
        return {"choices": [{"message": {"content": "```c\nint f(void) { return 1; }\n```"}}]}
    def evaluate(self, request):
        self.calls.append("evaluate")
        if isinstance(self.response, Exception): raise self.response
        return self.response or {"request_digest": request["request_digest"], "candidate_id": request["candidate_id"], "stages": []}


class Publisher:
    def __init__(self): self.published = []
    def publish(self, run_id, manifest_digest, manifest):
        old = self.lookup_receipt(run_id, manifest_digest)
        if old: return old
        self.published.append((run_id, manifest_digest, manifest)); return PublisherReceipt(run_id, manifest_digest, "final-" + run_id)
    def lookup_receipt(self, run_id, manifest_digest):
        for item in self.published:
            if item[0] == run_id:
                return PublisherReceipt(run_id, item[1], "final-" + run_id)
        return None


def make_spec(training=None):
    return ExperimentSpec(1, "run", "fake/v1", "tasks/v1", "generation/v1", "evaluation/v1", training,
        TargetBindings("gen", "eval", "train" if training else None), SplitBindings("train", None, "held_out"), {"store": "local"})


def setup(training=None):
    generated, evaluated, trainer_target = Target("gen", "generation"), Target("eval", "evaluation"), Target("train", "training")
    registry = TargetRegistry((generated, evaluated, trainer_target), {
        role: CapabilityRequirement("linux", frozenset({"verified_no_network"})) for role in ("generation", "evaluation", "training")})
    profiles = ProfileRegistry(); profiles.register(Profile())
    directory = tempfile.TemporaryDirectory()
    publisher = Publisher()
    root = Path(directory.name).resolve()
    return directory, generated, evaluated, ExperimentOrchestrator(profiles, registry, None, ArtifactStore(root / "artifacts"), JobLedger(root / "ledger.sqlite"), lambda: 1.0, publisher), publisher


class OrchestratorTests(unittest.TestCase):
    def test_no_training_lifecycle_publishes_after_jobs_and_keeps_evidence(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        result = orchestrator.run(make_spec(), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        self.assertEqual(result.phase, LifecyclePhase.PUBLISH)
        self.assertEqual(len(publisher.published), 1)
        self.assertEqual(result.manifest["training"], None)
        self.assertTrue(result.manifest["artifact_digests"])
        self.assertEqual(generated.calls, ["generate"]); self.assertEqual(evaluated.calls, ["evaluate"])

    def test_capability_drift_after_prepare_blocks_publication(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        original = generated.generate
        def drift(request):
            generated.capability = CapabilityManifest("linux", frozenset({"verified_no_network"}), "v2")
            return original(request)
        generated.generate = drift
        with self.assertRaises(CapabilityError):
            orchestrator.run(make_spec(), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        self.assertEqual(publisher.published, [])

    def test_oracle_error_blocks_task_and_infrastructure_exhaustion_is_incomplete(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        evaluated.response = {"request_digest": "placeholder", "candidate_id": "placeholder", "stages": []}
        def oracle_error(request):
            return {"request_digest": request["request_digest"], "candidate_id": request["candidate_id"],
                    "stages": [{"schema_version": 1, "stage": "oracle", "status": "oracle_error", "detail": "bad", "payload": {}}]}
        evaluated.evaluate = oracle_error
        with self.assertRaises(OracleError): orchestrator.run(make_spec(), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        self.assertEqual(publisher.published, [])
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        evaluated.response = TimeoutError("lost")
        result = orchestrator.run(make_spec(), {"id": "task2", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}}, retries=1)
        self.assertEqual(result.status, "incomplete"); self.assertEqual(publisher.published, [])
        self.assertEqual(result.manifest["attempts"][-1]["attempts"], 2)

    def test_invalid_transition_and_resume_do_not_duplicate_work_or_publication(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        with self.assertRaises(TransitionError): orchestrator.transition(LifecyclePhase.GENERATE)
        args = (make_spec(), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        first = orchestrator.run(*args, run_id="same")
        second = orchestrator.run(*args, run_id="same")
        self.assertIs(first, second); self.assertEqual(generated.calls.count("generate"), 1); self.assertEqual(len(publisher.published), 1)

    def test_training_records_checkpoint_held_out_lineage(self):
        directory, generated, evaluated, orchestrator, publisher = setup("train/v1")
        self.addCleanup(directory.cleanup)
        policy = FunctionalGatePolicy(1, "fake/v1", "fake/functional", {"fake/score": 1})
        held = TaskSpec(1, "held", {"description": "held", "signature": "int f(void);", "task_release": "tasks/v1", "split": "held_out"})
        result = orchestrator.run(make_spec("train/v1"), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}}, held_out_task=held, held_out_oracle_bundle={"limits": {"held": D("e")}}, trainer=FakeTrainerAdapter(), reward_policy=policy)
        self.assertIsNotNone(result.manifest["training"])
        self.assertEqual(result.manifest["checkpoint_evaluation"]["split"], "held_out")
        self.assertEqual(generated.calls.count("generate"), 2)
        self.assertEqual(evaluated.calls.count("evaluate"), 2)
        self.assertEqual(len(result.manifest["held_out"]["evidence"]), 1)
        self.assertIsNone(generated.requests[0]["checkpoint_digest"])
        self.assertEqual(generated.requests[1]["checkpoint_digest"], result.manifest["training"]["checkpoint"]["digest"])
        held_plan = {"model": "fake", "system_prompt": "C", "sampling": {}, "task_revision": "held_out"}
        sealed = result.manifest["sealed"]
        held_input = {"sealed": sealed, "held_out_task": canonical_digest(held.to_dict()),
                      "generation_plan": canonical_digest(held_plan), "checkpoint": result.manifest["training"]["checkpoint"]["digest"], "seed": 1}
        self.assertIsNotNone(orchestrator.ledger.find_job("run", "heldout_generate", canonical_digest({"input": held_input, "retry": 0})))
        changed = {**held_input, "generation_plan": canonical_digest({**held_plan, "system_prompt": "changed"})}
        self.assertIsNone(orchestrator.ledger.find_job("run", "heldout_generate", canonical_digest({"input": changed, "retry": 0})))

    def test_fresh_resume_requeues_incomplete_exact_job(self):
        directory, generated, evaluated, first, publisher = setup()
        self.addCleanup(directory.cleanup)
        evaluated.response = TimeoutError("down")
        args = (make_spec(), {"id": "resume", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        self.assertEqual(first.run(*args, run_id="resume", retries=0).status, "incomplete")
        evaluated.response = None
        fresh = ExperimentOrchestrator(first.profile_registry, first.target_registry, None, first.artifact_store, first.ledger, first.clock, publisher)
        self.assertEqual(fresh.run(*args, run_id="resume", retries=0).status, "succeeded")

    def test_invalid_heldout_rejects_before_preflight(self):
        directory, generated, evaluated, orchestrator, publisher = setup("train/v1")
        self.addCleanup(directory.cleanup)
        class Registry:
            def preflight(self, spec): raise AssertionError("must not preflight")
        orchestrator.target_registry = Registry()
        policy = FunctionalGatePolicy(1, "fake/v1", "fake/functional", {"fake/score": 1})
        with self.assertRaises(SchemaError):
            orchestrator.run(make_spec("train/v1"), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}}, trainer=FakeTrainerAdapter(), reward_policy=policy)

    def test_fresh_orchestrator_rehydrates_published_run_without_duplicate_jobs(self):
        directory, generated, evaluated, first, publisher = setup()
        self.addCleanup(directory.cleanup)
        args = (make_spec(), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        first.run(*args, run_id="durable")
        # A new process-equivalent coordinator uses the same durable services.
        second = ExperimentOrchestrator(first.profile_registry, first.target_registry, None, first.artifact_store, first.ledger, first.clock, publisher)
        second.run(*args, run_id="durable")
        self.assertEqual(generated.calls.count("generate"), 1)
        self.assertEqual(evaluated.calls.count("evaluate"), 1)
        self.assertEqual(len(publisher.published), 1)

    def test_publisher_failure_leaves_ledger_unpublished_for_later_retry(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        def fail_once(run_id, manifest_digest, manifest):
            publisher.publish = Publisher.publish.__get__(publisher, Publisher)
            return None
        publisher.publish = fail_once
        args = (make_spec(), {"id": "task", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        with self.assertRaises(RuntimeError): orchestrator.run(*args, run_id="publish-retry")
        self.assertEqual(publisher.published, [])
        fresh = ExperimentOrchestrator(orchestrator.profile_registry, orchestrator.target_registry, None, orchestrator.artifact_store, orchestrator.ledger, orchestrator.clock, publisher)
        fresh.run(*args, run_id="publish-retry")
        self.assertEqual(len(publisher.published), 1)

    def test_crash_after_external_publish_reconciles_matching_receipt(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        original = orchestrator.ledger.publish
        called = []
        def crash(job, digest):
            called.append(True)
            raise RuntimeError("crash")
        orchestrator.ledger.publish = crash
        args = (make_spec(), {"id": "crash", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        with self.assertRaises(RuntimeError): orchestrator.run(*args, run_id="crash")
        orchestrator.ledger.publish = original
        fresh = ExperimentOrchestrator(orchestrator.profile_registry, orchestrator.target_registry, None, orchestrator.artifact_store, orchestrator.ledger, orchestrator.clock, publisher)
        self.assertEqual(fresh.run(*args, run_id="crash").status, "succeeded")
        self.assertEqual(len(publisher.published), 1)

    def test_mismatching_existing_receipt_fails_closed(self):
        directory, generated, evaluated, orchestrator, publisher = setup()
        self.addCleanup(directory.cleanup)
        publisher.published.append(("bad", D("f"), {}))
        args = (make_spec(), {"id": "bad", "description": "x", "signature": "int f(void);"}, {"model": "fake", "system_prompt": "C", "sampling": {}}, (1,), {"limits": {}})
        with self.assertRaises(CapabilityError): orchestrator.run(*args, run_id="bad")


if __name__ == "__main__": unittest.main()
