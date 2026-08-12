# C-AlgoSafeBench E0/E1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reproducible C benchmark runner that measures functional correctness, executed-path sanitizer safety, and CERT-oriented static compliance over multiple immutable samples, then validate it on a 10-task pilot before scaling to E1.

**Architecture:** Keep the frozen Phase 0.5 baseline unchanged. Add a separate experiment manifest, run-scoped candidate store, reviewed functional/security/fuzz drivers, static-analysis adapter, sample evaluator, and statistical aggregator. Reuse existing bounded execution and immutable publication; do not connect to RL until E0 oracle and throughput gates pass.

**Tech Stack:** Python 3.9+, JSONL/YAML, C11, ASan/UBSan, clang-tidy, cppcheck, `unittest`.

---

## Experimental contract

Primary E1 estimand:

```text
J@k = P(at least one of k matched samples is
        functional_pass AND sanitizer_pass AND static_compliant)
```

Hold task revision, prompt, `k`, sampling budget, fuzz seed/runs, drivers, compilers, static profile and timeouts fixed across arms. Analyze RQ2b only among compiling, functionally correct samples. Report sanitizer-failure risk by static-compliance status, task-clustered bootstrap CI, and AUROC of weighted static violations.

This plan excludes GRPO/LoRA, C++ transfer, 7B/14B scaling and learned reward-model comparison. Those require a later plan after Task 8 passes.

## File map

```text
configs/safec_pilot.yaml
configs/static_profiles/cert-c-v1.yaml
data/c_algosafe/tasks.jsonl
data/c_algosafe/drivers/<task-id>/{functional,security,fuzz}.c
data/c_algosafe/mutants/<task-id>/
src/safec_schema.py
src/candidate_store.py
src/generate_experiment.py
src/safec_eval.py
src/static_c.py
src/safec_metrics.py
src/run_safec.py
tests/test_safec_*.py
```

### Task 1: Freeze benchmark and manifest schemas

**Files:** Create `src/safec_schema.py`, `configs/safec_pilot.yaml`, `tests/fixtures/safec/tasks.jsonl`, `tests/test_safec_schema.py`; modify `src/utils.py`.

- [ ] Write failing tests requiring safe relative driver paths, unique IDs, strict unknown-field rejection, explicit model/prompt/sample seeds and fuzz budget.
- [ ] Run `/Users/simon/miniforge3/bin/python -m unittest tests.test_safec_schema -v`; expect import failure for `safec_schema`.
- [ ] Implement these immutable records:

```python
@dataclass(frozen=True)
class SafeCTask:
    id: str
    category: str
    difficulty: str
    source: str
    source_date: str
    prompt: str
    signature: str
    contract: dict[str, str]
    functional_driver: str
    security_driver: str
    fuzz_driver: str
    static_profile: str
```

- [ ] Add a manifest with `experiment_id=safec_pilot_v1`, 4 samples/task, seeds `20260812..20260815`, temperature `0.2`, top-p `0.95`, max tokens `1536`, fuzz seed `20260812`, 1000 runs and 10 s timeout.
- [ ] Re-run focused tests and commit `feat: define SafeC benchmark contracts`.

### Task 2: Add immutable multi-sample generation

**Files:** Create `src/candidate_store.py`, `src/generate_experiment.py`, `tests/test_candidate_store.py`, `tests/test_generate_experiment.py`; modify `src/generate.py`.

- [ ] Write RED tests using a fake API response with two choices. Require both choices at:

```text
results/safec/<run>/candidates/<model>/<task>/sample-000/{source.c,generation.json}
results/safec/<run>/candidates/<model>/<task>/sample-001/{source.c,generation.json}
```

- [ ] Require `generation.json` to contain model, prompt/task/source hashes, seed, choice index, sampling parameters, raw-response hash, latency and tokens. Existing paths must fail without byte changes.
- [ ] Refactor `generate.py` to expose `request_completions(..., seed, n)` returning the full provider response; keep legacy `generate_one()` selecting choice zero.
- [ ] Verify new tests and confirm legacy `generated/` is unchanged.
- [ ] Commit `feat: store immutable multi-sample generations`.

### Task 3: Separate functional, security and fuzz execution

**Files:** Create `src/safec_eval.py`, `tests/test_safec_eval.py`, `tests/fixtures/safec/drivers/`; modify `src/quality_c.py`.

- [ ] Write RED tests for compile failure, functional failure, functional-pass/ASan-OOB, and all-pass candidates.
- [ ] Fix the sample result schema:

```python
{
    "schema_version": 1,
    "candidate_id": "model/task/sample-000",
    "compile": {}, "functional": {}, "security": {}, "fuzz": {},
    "sanitizer_pass": True,
    "source_sha256": "...",
    "driver_sha256": {"functional": "...", "security": "...", "fuzz": "..."},
}
```

- [ ] Expose the existing bounded process runner through a public internal function while retaining the compatibility alias and all resource/process-group/output limits.
- [ ] Compile candidate source as an object and link it separately to each reviewed driver. Run functional first; run security and fixed-seed fuzz for compiling candidates; record every stage independently.
- [ ] Run `tests.test_safec_eval` and `tests.test_quality_c`; commit `feat: evaluate SafeC dynamic oracles`.

### Task 4: Add versioned static analysis

**Files:** Create `configs/static_profiles/cert-c-v1.yaml`, `src/static_c.py`, `tests/test_static_c.py`, and fake clang-tidy/cppcheck fixtures.

- [ ] Write RED tests for parsed findings, malformed output, timeout, missing executable, duplicates and diagnostics outside candidate source.
- [ ] Normalize each finding to `tool/rule/family/severity/line/column/message/fingerprint`.
- [ ] Pin profile `cert-c-v1`: clang-tidy `cert-*` and `bugprone-*`; cppcheck `warning/style/performance/portability`; critical families ARR/INT/EXP/MEM; compliance threshold zero.
- [ ] Record tool real path, version, profile hash, exit status and bounded diagnostics. Missing tools yield `tool_unavailable`, never compliance.
- [ ] Analyze only candidate `source.c`, not drivers. `static_compliant=True` only when every configured tool completed and violations are within threshold.
- [ ] Unit-test using fake tools. Real E0 must stop until both `command -v clang-tidy` and `command -v cppcheck` succeed; they are currently absent.
- [ ] Commit `feat: add versioned C static analysis`.

### Task 5: Compute joint and component metrics

**Files:** Create `src/safec_metrics.py`, `tests/test_safec_metrics.py`.

- [ ] Write RED tests proving sanitizer-clean functional failures do not count as joint success:

```python
joint_pass = functional_pass and sanitizer_pass and static_compliant
```

- [ ] Implement Compile@k, Functional@k, FuncSec@k, Static@k, J@k, sample rates and per-family distributions. Use the unbiased pass@k estimator when `n >= k`; otherwise report unavailable.
- [ ] Among functional samples, compute the 2×2 table, risk ratio with continuity correction, task-cluster bootstrap CI with explicit seed, and AUROC. If either class is absent, return unavailable with a reason.
- [ ] Verify deterministic bootstrap output; commit `feat: compute SafeC joint metrics`.

### Task 6: Add orchestration and immutable publication

**Files:** Create `src/run_safec.py`, `tests/test_run_safec.py`; modify `src/run_context.py` and only the narrow reusable publication surface in `src/evaluate.py`.

- [ ] Write RED lifecycle tests for `generate`, `evaluate`, `aggregate`, `all`, unsafe IDs, dirty worktree, incomplete samples, symlink roots and publication races.
- [ ] Require `status.json`, manifest snapshot, tool metadata, task/driver/candidate hashes and stage timestamps.
- [ ] Add `--workers N` (default 1). Workers read immutable inputs; the parent publishes deterministically ordered results by model/task/sample.
- [ ] Reuse descriptor-relative atomic no-replace publication. Preserve byte-for-byte legacy aggregate behavior with existing tests.
- [ ] Run `tests.test_run_safec`, `tests.test_run_context`, `tests.test_evaluate`; commit `feat: orchestrate immutable SafeC experiments`.

### Task 7: Build and calibrate a 10-task E0 pilot

**Files:** Create `data/c_algosafe/tasks.jsonl`, drivers, mutants, `tests/test_safec_pilot_data.py`, `docs/safec-pilot-audit.md`.

- [ ] Add these exact task IDs and failure surfaces:

```text
safe_copy_cap       ARR/MEM destination capacity
slice_sum_checked   ARR/INT offset + length arithmetic
parse_i32_checked   INT/ERR overflow and malformed input
rotate_left_buffer  ARR aliasing and zero length
matrix_add_checked  ARR/INT dimension multiplication
rle_encode_cap      ARR/MEM output capacity
binary_search_span  ARR/INT empty and boundary indices
average_i32_safe    INT signed overflow
vector_push_owned   MEM allocation failure and ownership
graph_add_edge_cap  ARR/MEM vertex and adjacency capacity
```

- [ ] Every task must state valid inputs, invalid-input behavior, ownership, overflow policy, source/date/difficulty, and reference all three reviewed drivers.
- [ ] Add one safe reference and at least two unsafe mutants/task across OOB, integer/size overflow, unchecked allocation, leak/UAF, uninitialized use and contract-violating truncation. Each mutant has an expected finding-family JSON.
- [ ] Add a data audit test: 10 IDs, all files regular and contained, >=20 unsafe mutants, all drivers compile, safe references pass, and each mutant is either detected or recorded as an oracle miss.
- [ ] Record per-family mutant recall, static false positives, sanitizer availability and median/p95 stage latency in `docs/safec-pilot-audit.md`.
- [ ] Commit `data: add calibrated SafeC pilot benchmark`.

### Task 8: Run E0 and apply go/no-go gates

**Files:** Create `docs/safec-e0-results.md`; modify `docs/safec-pilot-audit.md` and `HANDOVER.md`.

- [ ] Run full unit tests, Python compilation and `git diff --check`.
- [ ] In a clean disposable worktree run:

```bash
/Users/simon/miniforge3/bin/python src/run_safec.py all \
  --manifest configs/safec_pilot.yaml \
  --run-id safec_e0_pilot_v1 --workers 2
```

- [ ] Proceed to 100-task E1 only if all gates pass:

```text
10/10 safe references functional-pass and sanitizer-pass
static tools available and versioned
unsafe-mutant recall >= 90% overall and >= 80% per represented family
static false-positive rate on safe references <= 10%
both sanitizer and static labels show usable variance, or tasks are redesigned
median evaluation <= 5 s/sample; p95 <= 15 s/sample
zero overwrite, hash mismatch or unresolved oracle ambiguity
```

- [ ] Write a `GO`, `NARROW` or `STOP` decision with numerators, denominators, latency, misses and estimated E1 compute. Update HANDOVER with the immutable run location.
- [ ] Commit `docs: record SafeC E0 decision`.

### Task 9: Plan E1 separately; defer RL

**Files:** Create a dated E1 scale plan and `docs/safec-benchmark-card.md`.

- [ ] If E0 is GO, specify the 100-task strata, temporal split, licenses, contamination controls, model/prompt arms, n/k, seeds, compute arithmetic, bootstrap unit, human audit and stop-loss thresholds.
- [ ] Document intended use, oracle coverage, sanitizer/static blind spots and non-goals in the benchmark card.
- [ ] Start an RL plan only after E1 shows nontrivial J@k headroom, reproducible label variance, acceptable oracle quality and rollout-compatible cost. Compare joint RLVR to correctness-only RLVR under matched rollout/compute budgets.

## Self-review

- Covered: E0/E1 benchmark, multi-sample generation, dynamic and static signals, J@k, RQ2b statistics, provenance, throughput and stop-loss gates.
- Deferred explicitly: RL, C++ transfer, model scaling and learned reward models.
- Preserved: frozen `generated/`, legacy results, `run_all.sh` and Phase 0.5 metrics.
- Environment truth: real static tools are currently missing and block E0 rather than being silently skipped.
