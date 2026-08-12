# Portable Experiment Kernel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a framework-independent experiment kernel that validates one `ExperimentSpec`, runs generation/evaluation/optional-training roles on independently replaceable targets, preserves immutable evidence, and supports General C now while leaving a tested extension seam for SafeC and industrial-control C.

**Architecture:** A pure contract layer owns canonical identities and failure semantics; registries resolve versioned `DomainProfile` and `ExecutionTarget` plugins; an orchestrator drives validate → prepare → generate → evaluate → optional train → held-out evaluate → publish. Device addresses and credentials live in a separate deployment inventory, while content-addressed artifacts and a SQLite job ledger make retries and migration reproducible.

**Tech Stack:** Python 3.9+, standard-library dataclasses/protocols/SQLite/HTTP, PyYAML already used by the repository, `unittest`; existing C generation and evaluation code is adapted rather than rewritten.

**Required reading:** [`../specs/2026-08-12-portable-experiment-kernel-design.md`](../specs/2026-08-12-portable-experiment-kernel-design.md), [`../../safe-c-proposal-framework-gap-2026-08-12.md`](../../safe-c-proposal-framework-gap-2026-08-12.md), and the frozen-baseline rules in [`../../../HANDOVER.md`](../../../HANDOVER.md).

---

## Scope and dependency gates

- This plan implements the public kernel plus `general_c/v1` compatibility. It does not run untrusted remote code, provision a host, train a model, or implement real industrial-control tasks.
- All tests use fake targets or reviewed local fixtures. Any later remote upload, service change, sandbox probe, candidate execution or training needs the explicit approval gate defined in the SafeC plan.
- The SafeC E0 plan starts only after Task 10 passes. Industrial-control v0.2 then adds a profile, task schema, trace oracle and scan harness without creating another pipeline.
- Preserve frozen `generated/**/code.c`, `results/summary.json` and `results/results.csv`. Public-kernel compatibility tests read copies or fixtures and never rewrite canonical artifacts.

## File structure

```text
src/experiment_kernel/
  __init__.py          public exports only
  canonical.py         canonical JSON and SHA-256 identities
  contracts.py         immutable public data contracts and failure classes
  spec.py              ExperimentSpec parsing and semantic validation
  profiles.py          DomainProfile protocol and versioned registry
  targets.py           target protocols, inventory and capability preflight
  artifacts.py         content-addressed immutable artifact store
  ledger.py            SQLite jobs, attempts, leases and publication state
  generation.py        Candidate creation and legacy vLLM adapter boundary
  evaluation.py        evaluator request/response boundary
  training.py          RewardPolicy/TrainerAdapter boundary
  orchestrator.py      lifecycle state machine
  cli.py               validate/run/resume entry point
src/domain_profiles/
  __init__.py
  general_c.py         adapter for current TaskSpec and baseline meanings
tests/fixtures/experiment_kernel/
  experiment.yaml
  inventory-a.yaml
  inventory-b.yaml
tests/test_kernel_*.py  focused contract, target, persistence and orchestration tests
docs/experiment-kernel.md
```

Each module has one owner. Domain packages may depend on `experiment_kernel`; the kernel must not import SafeC or industrial-control packages.

### Task 1: Freeze canonical identities and public contracts

**Files:** Create `src/experiment_kernel/__init__.py`, `src/experiment_kernel/canonical.py`, `src/experiment_kernel/contracts.py`, `tests/test_kernel_contracts.py`.

- [ ] **Step 1: Write RED contract tests**

Test deterministic identity, immutable tuples, safe logical paths and disjoint failure classes:

```python
from experiment_kernel.contracts import Candidate, StageResult, StageStatus
from experiment_kernel.canonical import canonical_digest

def test_identity_ignores_dictionary_insertion_order():
    assert canonical_digest({"b": 2, "a": 1}) == canonical_digest({"a": 1, "b": 2})

def test_candidate_identity_has_no_device_fields():
    candidate = Candidate.create(
        task_id="c001", task_revision="sha256:" + "1" * 64,
        model_id="model/rev", prompt_digest="sha256:" + "2" * 64,
        sampling={"temperature": 0}, seed=7, raw_response=b"int f(void){return 1;}",
        sources={"code.c": b"int f(void){return 1;}"},
    )
    assert "host" not in candidate.to_dict()
    assert candidate.candidate_id == Candidate.from_dict(candidate.to_dict()).candidate_id

def test_stage_status_keeps_infrastructure_separate_from_candidate_failure():
    assert StageResult("compile", StageStatus.FAIL, {}).is_candidate_failure
    assert not StageResult("compile", StageStatus.INFRASTRUCTURE_ERROR, {}).is_candidate_failure
```

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_contracts -v`
Expected: `ModuleNotFoundError: No module named 'experiment_kernel'`.

- [ ] **Step 3: Implement the minimal contracts**

Use canonical UTF-8 JSON with sorted keys and compact separators. Define `SchemaError`, `CapabilityError`, `OracleError`, `InfrastructureError`, `StageStatus`, `TaskSpec`, `Candidate`, `StageResult`, `ExecutionEvidence`, `NamedSignal`, `SignalVector`, `CheckpointArtifact` and `RunManifest`. Every `from_dict` must reject unknown fields, wrong schema versions, unsafe paths, non-hex digests and non-JSON values. Use tuples/frozen dataclasses at the public boundary and include `to_dict` round trips.

```python
def canonical_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")

def canonical_digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()
```

`Candidate.create` computes source and raw-response hashes, then derives `candidate_id` only from task/model/prompt/sampling/seed/content identities. It must never accept hostname, address, username or absolute path fields.

- [ ] **Step 4: Run focused tests and compatibility compile**

Run:

```bash
/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_contracts -v
/Users/simon/miniforge3/bin/python -m py_compile src/experiment_kernel/*.py tests/test_kernel_contracts.py
```

Expected: focused tests pass and `py_compile` exits 0.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel tests/test_kernel_contracts.py
git commit -m "feat: define portable experiment contracts"
```

### Task 2: Parse and validate `ExperimentSpec`

**Files:** Create `src/experiment_kernel/spec.py`, `tests/test_kernel_spec.py`, `tests/fixtures/experiment_kernel/experiment.yaml`.

- [ ] **Step 1: Write RED parsing tests**

Cover exact schema version, unknown fields, safe logical IDs, null training, split disjointness and absence of deployment details:

```python
def test_portable_spec_uses_logical_target_ids(tmp_path):
    spec = load_experiment_spec(FIXTURES / "experiment.yaml")
    assert spec.targets.generation == "generation_current"
    assert "100." not in spec.canonical_bytes().decode()
    assert "/Users/" not in spec.canonical_bytes().decode()

def test_train_and_held_out_must_be_disjoint():
    payload = valid_payload()
    payload["splits"] = {"train": "shared", "development": "pilot", "held_out": "shared"}
    with self.assertRaisesRegex(SchemaError, "disjoint"):
        ExperimentSpec.from_dict(payload)
```

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_spec -v`
Expected: import failure for `experiment_kernel.spec`.

- [ ] **Step 3: Implement strict parsing**

Define frozen `TargetBindings` and `SplitBindings`, plus `ExperimentSpec` with exactly:

```text
schema_version, experiment_id, domain_profile, task_release,
generation_plan, evaluation_plan, training_plan, targets, splits,
artifact_policy
```

`load_experiment_spec(path)` reads bytes exactly once, uses `yaml.safe_load`, validates the root object, returns the immutable object and retains `source_digest`. Reject any address, URL, SSH user, provider instance or absolute filesystem path recursively under portable spec fields.

Fixture values must match the approved design: `safe_c/v1`, `c_algosafe/v1`, three logical target IDs, development `pilot`, held-out `test`, and null train/training for E0.

- [ ] **Step 4: Run focused tests**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_spec -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/spec.py tests/test_kernel_spec.py tests/fixtures/experiment_kernel/experiment.yaml
git commit -m "feat: validate portable experiment specifications"
```

### Task 3: Add the versioned `DomainProfile` registry and General C adapter

**Files:** Create `src/experiment_kernel/profiles.py`, `src/domain_profiles/__init__.py`, `src/domain_profiles/general_c.py`, `tests/test_kernel_profiles.py`; modify `src/task_schema.py` only to expose a conversion helper without changing legacy validation.

- [ ] **Step 1: Write RED profile tests**

```python
def test_general_c_profile_converts_legacy_task_without_mutation():
    legacy = valid_task()
    before = copy.deepcopy(legacy)
    task = GeneralCProfile().validate_task(legacy)
    assert legacy == before
    assert task.domain_profile == "general_c/v1"
    assert [stage.stage_id for stage in GeneralCProfile().evaluation_stages()] == [
        "compile", "functional"
    ]

def test_mock_industrial_profile_uses_public_extension_seam():
    registry = ProfileRegistry()
    registry.register(MockIndustrialProfile())
    profile = registry.resolve("industrial_control_c/test-v1")
    assert profile.derive_domain_signals(stateful_evidence())[0].name == \
        "industrial_control_c/stateful_correct"
```

Also assert duplicate registration and unknown profile IDs fail closed, and the mock industrial profile requires no changes to the registry, orchestrator or evidence schema.

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_profiles -v`
Expected: import failure for `experiment_kernel.profiles`.

- [ ] **Step 3: Implement the protocol and adapter**

Define:

```python
class DomainProfile(Protocol):
    profile_id: str
    def validate_task(self, raw: object) -> TaskSpec: ...
    def build_oracles(self, task: TaskSpec) -> Tuple[OracleSpec, ...]: ...
    def evaluation_stages(self) -> Tuple[StageSpec, ...]: ...
    def derive_domain_signals(self, evidence: ExecutionEvidence) -> Tuple[NamedSignal, ...]: ...
    def metric_policy(self) -> MetricPolicy: ...
```

`GeneralCProfile` delegates existing field checks to `task_schema.validate_task`, converts tests into versioned `domain_payload`, declares compile/functional stages, and derives namespaced compile/functional/test-pass signals matching the frozen baseline definitions. The industrial test double remains inside the test module; do not create a production industrial implementation.

- [ ] **Step 4: Verify legacy and new behavior**

Run:

```bash
/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_profiles tests.test_task_schema -v
```

Expected: both suites pass; current legacy tasks still load.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/profiles.py src/domain_profiles src/task_schema.py tests/test_kernel_profiles.py
git commit -m "feat: register reusable C domain profiles"
```

### Task 4: Implement portable targets, inventories and capability preflight

**Files:** Create `src/experiment_kernel/targets.py`, `tests/test_kernel_targets.py`, `tests/fixtures/experiment_kernel/inventory-a.yaml`, `tests/fixtures/experiment_kernel/inventory-b.yaml`.

- [ ] **Step 1: Write RED target tests**

Verify inventories may differ in address/provider/path while the same spec and candidate digests remain unchanged; capability selection must be explicit and fail closed:

```python
def test_inventory_migration_does_not_change_portable_identities():
    spec = load_experiment_spec(FIXTURES / "experiment.yaml")
    before = spec.digest
    a = load_deployment_inventory(FIXTURES / "inventory-a.yaml")
    b = load_deployment_inventory(FIXTURES / "inventory-b.yaml")
    assert a["evaluation_current"].endpoint != b["evaluation_current"].endpoint
    assert spec.digest == before

def test_preflight_rejects_missing_sandbox_capability():
    requirement = CapabilityRequirement(os="linux", features=("asan", "verified_no_network"))
    with self.assertRaisesRegex(CapabilityError, "verified_no_network"):
        match_capabilities(requirement, manifest(features=("asan",)))
```

Test unknown target ID, role mismatch, stale/changed capability digest, secret-like keys in checked-in example inventory, and health failure.

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_targets -v`
Expected: import failure for `experiment_kernel.targets`.

- [ ] **Step 3: Implement target boundaries**

Define `ExecutionTarget`, specialized `GenerationTarget`, `EvaluationTarget`, `TrainingTarget`, `CapabilityManifest`, `CapabilityRequirement`, `DeploymentBundle`, `DeploymentReceipt`, `HealthReport`, `TargetBinding` and `TargetRegistry`. Inventory loading reads once and contains endpoints/options only; credentials are environment-variable references such as `credential_env: CODING_AGENT_TOKEN`, never values.

`preflight(spec, inventory, registry, requirements)` resolves all enabled roles, checks `target_kind`, health, protocol version, capability predicates and deployment receipt digest, then returns a sealed tuple of bindings. Do not silently choose another target after sealing.

- [ ] **Step 4: Run focused tests**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_targets tests.test_kernel_spec -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/targets.py tests/test_kernel_targets.py tests/fixtures/experiment_kernel/inventory-*.yaml
git commit -m "feat: preflight portable execution targets"
```

### Task 5: Add immutable artifact storage and resumable job ledger

**Files:** Create `src/experiment_kernel/artifacts.py`, `src/experiment_kernel/ledger.py`, `tests/test_kernel_artifacts.py`, `tests/test_kernel_ledger.py`.

- [ ] **Step 1: Write RED persistence tests**

Test atomic content-addressed writes, collision rejection, verified reads, lease expiry, idempotent attempts and exactly-once publication:

```python
def test_artifact_store_is_content_addressed_and_never_overwrites(tmp_path):
    store = ArtifactStore(tmp_path)
    ref = store.put_bytes(b"candidate", media_type="text/x-c")
    assert store.read_bytes(ref) == b"candidate"
    with patch.object(store, "_digest_bytes", return_value=ref.digest):
        with self.assertRaises(ArtifactCollisionError):
            store.put_bytes(b"different", media_type="text/x-c")

def test_expired_attempt_can_resume_without_duplicate_publication(tmp_path):
    ledger = JobLedger(tmp_path / "jobs.sqlite3")
    ledger.add_job("evaluate:c001:7", request_digest="sha256:" + "1" * 64)
    first = ledger.claim("worker-a", now=10, lease_seconds=5)
    second = ledger.claim("worker-b", now=16, lease_seconds=5)
    assert first.job_id == second.job_id
    ledger.complete(second.attempt_id, result_digest="sha256:" + "2" * 64)
    assert ledger.publish(second.job_id, "sha256:" + "2" * 64)
    assert not ledger.publish(second.job_id, "sha256:" + "2" * 64)
```

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_artifacts tests.test_kernel_ledger -v`
Expected: module import failures.

- [ ] **Step 3: Implement storage**

`ArtifactStore` writes beneath `<root>/sha256/<first-two>/<remaining>` using a same-directory temporary file, `fsync`, exclusive final creation and post-write digest verification. It rejects symlinks and returns logical `ArtifactRef` values without leaking host paths.

`JobLedger` uses SQLite transactions and tables `runs`, `jobs`, `attempts`, `publications`. Job identity is `(run_id, stage, logical_input_digest)`. States are `pending/running/succeeded/failed/incomplete`; infrastructure retry creates an attempt, never a new scientific sample. Store artifact digests, not evidence bodies.

- [ ] **Step 4: Run concurrency-focused tests**

Run:

```bash
/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_artifacts tests.test_kernel_ledger -v
```

Expected: all tests pass, including two connections racing to claim one job.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/artifacts.py src/experiment_kernel/ledger.py tests/test_kernel_artifacts.py tests/test_kernel_ledger.py
git commit -m "feat: persist immutable experiment jobs and artifacts"
```

### Task 6: Adapt generation and evaluation without duplicating pipeline logic

**Files:** Create `src/experiment_kernel/generation.py`, `src/experiment_kernel/evaluation.py`, `tests/test_kernel_generation.py`, `tests/test_kernel_evaluation.py`; modify `src/generate.py`, `src/quality_c.py` only to expose existing pure operations behind adapters.

- [ ] **Step 1: Write RED adapter tests**

Use fake targets. Assert one provider request maps to one immutable Candidate, raw response is retained, source extraction is deterministic, evaluator stage envelopes preserve stdout/stderr/artifact hashes, and infrastructure failures never become `StageStatus.FAIL`.

```python
def test_generation_request_is_device_neutral():
    request = build_generation_request(task(), plan(), seed=20260812)
    assert set(request) == {"task", "messages", "model", "sampling", "seed"}

def test_evaluator_transport_failure_is_not_model_failure():
    target = FakeEvaluationTarget(error=TimeoutError("lost"))
    result = evaluate_candidate(target, candidate(), oracle_bundle())
    assert result.stages[0].status is StageStatus.INFRASTRUCTURE_ERROR
    assert not result.stages[0].is_candidate_failure
```

Add source-integrity tests proving adapters do not modify frozen `code.c`, and request/response digests remain identical across two fake endpoints.

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_generation tests.test_kernel_evaluation -v`
Expected: import failures for the two adapter modules.

- [ ] **Step 3: Implement thin adapters**

Move no CLI parsing and no filesystem globals into the kernel. Expose pure legacy helpers for message construction, response extraction and reviewed local assessment; keep current commands backward compatible. `generate_candidates` loops fixed seeds with one `n=1` request per candidate and persists raw response before extraction. `evaluate_candidate` sends only artifact/oracle/limit identities to a target and validates the returned evidence schema and request digest.

- [ ] **Step 4: Run targeted legacy regressions**

Run:

```bash
/Users/simon/miniforge3/bin/python -m unittest \
  tests.test_kernel_generation tests.test_kernel_evaluation \
  tests.test_extract_code tests.test_quality_c -v
```

Expected: all tests pass; inspect `git diff -- generated results` and expect no changes.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/generation.py src/experiment_kernel/evaluation.py \
  src/generate.py src/quality_c.py tests/test_kernel_generation.py tests/test_kernel_evaluation.py
git commit -m "feat: adapt generation and evaluation to portable targets"
```

### Task 7: Add optional reward and trainer boundaries

**Files:** Create `src/experiment_kernel/training.py`, `tests/test_kernel_training.py`.

- [ ] **Step 1: Write RED separation tests**

```python
def test_reward_policy_does_not_mutate_evidence():
    evidence = execution_evidence()
    before = evidence.to_dict()
    reward = FunctionalGatePolicy(version="v1", weights={"safe_c/asan": 1.0}).score(signal_vector())
    assert evidence.to_dict() == before
    assert reward.policy_digest.startswith("sha256:")

def test_checkpoint_evaluation_cannot_use_training_split():
    with self.assertRaisesRegex(SchemaError, "held_out"):
        build_checkpoint_evaluation(checkpoint(), split="train")
```

Test adapter replacement preserves public request/result schemas and training-disabled specs never resolve a TrainingTarget.

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_training -v`
Expected: import failure for `experiment_kernel.training`.

- [ ] **Step 3: Implement policy and adapter protocols**

Define versioned `RewardPolicy`, `RewardRecord`, `TrainingRequest`, `TrainerAdapter`, and `build_checkpoint_evaluation`. Provide only a deterministic `FunctionalGatePolicy` and `FakeTrainerAdapter` for contract tests. Do not import TRL, veRL, OpenRLHF or rLLM; future adapters translate their framework types at this boundary.

- [ ] **Step 4: Run focused tests**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_training tests.test_kernel_contracts -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/training.py tests/test_kernel_training.py
git commit -m "feat: separate reward and trainer adapters"
```

### Task 8: Implement the lifecycle orchestrator and sealed manifest

**Files:** Create `src/experiment_kernel/orchestrator.py`, `tests/test_kernel_orchestrator.py`.

- [ ] **Step 1: Write RED lifecycle tests**

Cover `VALIDATE → PREPARE → GENERATE → EVALUATE → AGGREGATE → PUBLISH`, optional training/held-out branch, resume, target drift, oracle error and infrastructure exhaustion:

```python
def test_e0_lifecycle_publishes_only_after_all_required_jobs_finish(tmp_path):
    run = fake_orchestrator(tmp_path).run(spec(training_plan=None))
    assert run.state == "published"
    assert run.manifest.training is None
    assert run.manifest.artifact_digests

def test_capability_drift_stops_without_silent_rebinding(tmp_path):
    orchestrator = fake_orchestrator(tmp_path, drift_after_prepare=True)
    with self.assertRaisesRegex(CapabilityError, "changed after sealing"):
        orchestrator.run(spec())
    assert not orchestrator.publisher.final_path.exists()
```

Assert `oracle_error` blocks the task, `infrastructure_error` retries according to the sealed policy and an exhausted run is `incomplete`, not a low model score.

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_orchestrator -v`
Expected: import failure for `experiment_kernel.orchestrator`.

- [ ] **Step 3: Implement explicit state transitions**

`ExperimentOrchestrator` receives all dependencies in its constructor: profile registry, target registry, inventory, artifact store, ledger and clock. It seals spec/task/plan/target/deployment/capability/code digests before generation. It verifies the same target digests before every role call and before atomic no-replace publication. The manifest records actual attempts, excluded infrastructure failures, signal derivation versions and held-out checkpoint lineage.

Do not add a generic DAG engine. Use explicit methods for the seven approved phases and reject invalid transitions.

- [ ] **Step 4: Run kernel tests**

Run: `/Users/simon/miniforge3/bin/python -m unittest 'tests.test_kernel_*' -v` is not supported by unittest module syntax; instead run:

```bash
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -p 'test_kernel_*.py' -v
```

Expected: all kernel tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/orchestrator.py tests/test_kernel_orchestrator.py
git commit -m "feat: orchestrate sealed portable experiments"
```

### Task 9: Add CLI validation and migration acceptance

**Files:** Create `src/experiment_kernel/cli.py`, `tests/test_kernel_cli.py`, `tests/test_kernel_migration.py`, `docs/experiment-kernel.md`; modify `README.md` usage only after behavior exists.

- [ ] **Step 1: Write RED CLI and migration tests**

Test `validate`, fake-target `run`, and `resume`; unknown commands/fields fail nonzero. The migration acceptance test runs the same fixture with inventory A and B and asserts identical ExperimentSpec/TaskSpec/Candidate/logical request/metric digests while deployment receipt and capability observation may differ.

```python
def test_only_inventory_changes_during_target_migration(tmp_path):
    a = run_fixture(tmp_path / "a", inventory="inventory-a.yaml")
    b = run_fixture(tmp_path / "b", inventory="inventory-b.yaml")
    assert a.portable_identity_projection() == b.portable_identity_projection()
    assert a.target_receipts != b.target_receipts
```

Add a negative migration test where inventory B lacks a required capability and no generation/evaluation call occurs.

- [ ] **Step 2: Verify RED**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_cli tests.test_kernel_migration -v`
Expected: import failure for `experiment_kernel.cli`.

- [ ] **Step 3: Implement CLI and operator documentation**

Commands:

```text
python -m experiment_kernel.cli validate --spec SPEC --inventory INVENTORY
python -m experiment_kernel.cli run --spec SPEC --inventory INVENTORY --artifacts DIR --ledger DB
python -m experiment_kernel.cli resume --run-id ID --inventory INVENTORY --artifacts DIR --ledger DB
```

`validate` performs no remote mutation. `run` refuses real targets unless their deployment receipts and approval token references are present; the initial implementation registers fake/local reviewed targets only. Documentation explains current Mac→vLLM topology, portable migration procedure, capability gates, artifact locations, failure meanings, cloud replacement boundary and the prohibition on treating sanitizer evidence as a safety proof.

- [ ] **Step 4: Run focused acceptance tests**

Run:

```bash
PYTHONPATH=src /Users/simon/miniforge3/bin/python -m experiment_kernel.cli validate \
  --spec tests/fixtures/experiment_kernel/experiment.yaml \
  --inventory tests/fixtures/experiment_kernel/inventory-a.yaml
/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_cli tests.test_kernel_migration -v
```

Expected: validation prints the spec digest and three logical role bindings; tests pass without network access.

- [ ] **Step 5: Commit**

```bash
git add src/experiment_kernel/cli.py tests/test_kernel_cli.py tests/test_kernel_migration.py \
  docs/experiment-kernel.md README.md
git commit -m "feat: validate and migrate experiment deployments"
```

### Task 10: Prove frozen General C compatibility and hand off to SafeC

**Files:** Create `tests/test_kernel_general_c_compat.py`, `docs/experiment-kernel-acceptance.md`; modify `HANDOVER.md`, `docs/superpowers/plans/2026-08-12-c-algosafe-e0-e1.md` only if implementation names changed from this plan.

- [ ] **Step 1: Capture immutable baseline expectations in a RED compatibility test**

Read the 12 current tasks and existing frozen result summaries without executing generated binaries. Assert `general_c/v1` exposes 12 tasks, 73 cases and derives the documented Compile@1/Functional@1/TestPassRate meanings from copied fixture evidence. Record and compare the pre-existing 12 `generated/*/code.c` digest manifest before and after the test.

- [ ] **Step 2: Run the compatibility test first**

Run: `/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_general_c_compat -v`
Expected before final wiring: FAIL on the first missing compatibility mapping, with no canonical artifact changes.

- [ ] **Step 3: Complete only the missing General C mappings**

Map legacy verdicts to public stage states explicitly:

```text
compile_error                         → compile/fail
runtime_error|timeout|wrong_answer|unexpected_output → functional/fail
pass                                  → compile/pass + functional/pass
missing/corrupt result                → oracle_error or infrastructure_error, never model fail
```

Do not recalculate or overwrite the frozen baseline outputs. Write acceptance results to the documentation file, including exact test commands, counts, digests, limitations and the statement that real remote evaluator/trainer deployment is not yet implemented.

- [ ] **Step 4: Run progressive final verification**

Run:

```bash
/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_general_c_compat -v
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -p 'test_kernel_*.py' -v
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -v
/Users/simon/miniforge3/bin/python -m py_compile src/*.py src/experiment_kernel/*.py src/domain_profiles/*.py tests/*.py
git diff --check
git status --short
```

Expected: focused compatibility, kernel suite and full suite pass; compilation and diff check exit 0; only intentional documentation/code changes plus the user's pre-existing untracked proposal are present.

- [ ] **Step 5: Commit and hand off**

```bash
git add tests/test_kernel_general_c_compat.py docs/experiment-kernel-acceptance.md \
  HANDOVER.md docs/superpowers/plans/2026-08-12-c-algosafe-e0-e1.md
git commit -m "test: verify portable kernel baseline compatibility"
```

After this commit, start the SafeC plan at its Task 1. Do not deploy to the current remote host until the SafeC remote-activity approval gate is reached and approved.

## Final self-review checklist

- Every approved design object has an owner: ExperimentSpec (Task 2), DomainProfile (Task 3), Targets/capabilities/deployment (Task 4), artifacts/ledger (Task 5), Candidate/evidence (Tasks 1/6), reward/training (Task 7), orchestration/manifest (Task 8), migration (Task 9), industrial extension seam and baseline compatibility (Tasks 3/10).
- Host address, SSH user, filesystem path, GPU model and cloud provider never contribute to portable experiment/task/candidate identities.
- Infrastructure and oracle errors remain distinct from candidate failures through persistence, metrics and publication.
- Real industrial control logic, real SafeC oracles, remote mutation and model training remain outside this plan.
- Before each commit, inspect the scoped diff and run the focused test. Broaden validation only when shared behavior changed or at Task 10.
