# SafeC E0 Implementation and E1/RL Gated Roadmap

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and calibrate a framework-independent SafeC benchmark system in which the Mac is the control/evidence plane and a pinned Linux worker is the authoritative C execution plane, then make a GO/NARROW/STOP decision before scaling to E1 or RL.

**Architecture:** Freeze `TaskSpec → Candidate → ExecutionEvidence → SignalVector → RunManifest` as project-owned protocols. The Mac schedules remote vLLM generation, stores immutable candidates, keeps a SQLite job ledger and computes statistics; the Linux worker exposes capability and evaluation APIs and runs staged functional/security/sanitizer/fuzz/static checks inside a verified no-network sandbox. Reward scalarization and trainer adapters remain separate from evidence and are deferred until E0/E1 validates oracle quality and cost.

**Tech Stack:** Python 3.10+, JSONL/YAML/SQLite, C11, GCC/Clang, ASan/UBSan/LSan, clang-tidy/cppcheck, gcov or LLVM coverage, HTTP over SSH/Tailscale, a verified sandbox, `unittest`.

**Required reading:** [`docs/safe-c-proposal-framework-gap-2026-08-12.md`](../../safe-c-proposal-framework-gap-2026-08-12.md). It contains the local implementation index, remote inventory, primary-source novelty audit and open-source framework decisions.

---

## Fixed scope and estimand

E0 is a 10-task oracle and systems calibration. E1 is a later 100-task zero-shot benchmark. This plan does not implement GRPO/LoRA, C++ transfer, learned reward models or 7B/14B training.

```text
J@k = P(at least one of k matched samples is
        functional_pass AND security_pass
        AND asan_pass AND ubsan_pass AND lsan_pass AND fuzz_pass
        AND static_profile_clean)
```

Sanitizer results are coverage-conditioned evidence, not safety proof. Static `profile_clean` means clean under pinned checkers/rules, not full MISRA/CERT compliance. Analyze static↔dynamic association only among compiling, functionally correct candidates. `infrastructure_failure` is retried or excluded and never converted to reward zero.

E0 freezes one arm: remote `qwen2.5-coder-7b-instruct` weights/tokenizer/config digest and capability digest, current system prompt digest, `n=4` samples/task, `k∈{1,4}`, temperature `0.2`, top-p `0.95`, max tokens `1536`, seeds `20260812..20260815`. Each seed makes exactly one provider request with `n=1`; 10 tasks produce exactly 40 terminal candidate outcomes after infrastructure retries. “Matched” means identical task/oracle bundle, prompt, sampling parameters, seed set, toolchain/sandbox profile and limits. Preflight uses read-only SSH on the remote model directory to derive weights/tokenizer/config digests and stops if stable digests are unavailable. Provider seed behavior is recorded as requested, not claimed as deterministic unless a replay test proves it.

Coverage is operationalized with a dedicated candidate-source coverage build (LLVM source-based coverage if Clang is selected, otherwise GCC `gcov`). Driver files are excluded from numerators and denominators. `CoverageEvidence` stores candidate covered/total lines and branches separately for functional, security and fuzz corpora, plus raw report hash, tool/version/flags and corpus digest. The exact same frozen corpora are replayed on coverage and sanitizer builds. Fuzz is fixed at seed `20260812`, 1000 iterations, max input 4096 bytes and 10 s wall budget/task. E0 uses coverage descriptively to interpret sanitizer evidence; it does not impose a universal percentage as a safety threshold.

## Global remote-activity approval and dependency gates

- Read-only SSH inventory/health commands may run without changing remote state.
- Any remote upload, `mkdir`, package/environment installation, service start/stop, sandbox canary/probe, candidate evaluation or cleanup requires one explicit user approval after local implementation and exact targets/commands are ready. Approval for one gate does not authorize later training changes.
- Dependency DAG: Tasks 1–6 are local and may use trusted fixtures only. Task 7 provisioning/network gate must PASS before Task 8 sandbox probe. Task 8 must PASS before Task 9 worker deployment. Any STOP blocks all untrusted candidate execution and proceeds only to a decision document.
- Generation gate: vLLM must bind loopback/Tailscale-only or be protected by a verified host ACL/firewall and authenticated/SSH-tunneled client path. `localhost:8000` without verified protection blocks E0 generation.

## Target topology

```text
Mac control/evidence plane
  TaskRegistry + RunManifest + SQLite JobLedger
    ├─ GenerationAdapter → remote vLLM :8000 → immutable Candidate
    └─ EvaluatorClient → SSH tunnel → Linux Evaluator API
                                      ├─ /v1/capabilities
                                      └─ /v1/evaluate[/batch]
                                           extract/compile/functional/security
                                           ASan/UBSan/LSan/fuzz/static in sandbox
                                             ↓
                                      immutable ExecutionEvidence
  Evidence → SignalVector → pass@k/J@k/CI/report
                         └─ future versioned RewardPolicy → thin trainer adapter
```

During E0 the evaluator binds loopback and is reached through SSH forwarding; do not expose another unauthenticated `localhost` service. The existing vLLM exposure is recorded as an operational risk and must not receive candidate execution credentials.

## File map

```text
configs/safec/pilot.yaml
configs/safec/hosts.yaml.example
configs/safec/static-cert-c-v1.yaml
data/c_algosafe/v1/tasks.jsonl
data/c_algosafe/v1/<task-id>/{functional,security,fuzz}.c
data/c_algosafe/v1/<task-id>/mutants/
src/safec/contracts.py
src/safec/candidate_store.py
src/safec/ledger.py
src/safec/generation.py
src/safec/executor.py
src/safec/static_analysis.py
src/safec/sandbox.py
src/safec/worker_api.py
src/safec/worker_client.py
src/safec/metrics.py
src/safec/cli.py
scripts/safec_remote_inventory.sh
scripts/safec_deploy_worker.sh
tests/test_safec_*.py
docs/safec/{architecture.md,pilot-audit.md,e0-results.md,benchmark-card.md}
```

### Task 1: Freeze framework-independent contracts

**Files:** Create `src/safec/__init__.py`, `src/safec/contracts.py`, `tests/test_safec_contracts.py`, `docs/safec/architecture.md`; modify `src/utils.py` only for a shared strict JSONL reader.

- [ ] Write RED tests for exact-version parsing, unknown fields, safe relative paths, digest validation and all three failure classes.
- [ ] Require these immutable dataclasses and JSON encodings:

```python
@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    task_digest: str
    model_id: str
    model_revision: str
    sample_index: int
    prompt_digest: str
    sampling: tuple[tuple[str, str | int | float], ...]
    raw_response_sha256: str
    source_sha256: str

class StageStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    SKIPPED = "skipped"
    UNAVAILABLE = "unavailable"
    ORACLE_ERROR = "oracle_error"
    INFRASTRUCTURE_ERROR = "infrastructure_error"

@dataclass(frozen=True)
class SignalVector:
    stages: tuple[tuple[str, StageStatus], ...]
    coverage: tuple["CoverageEvidence", ...]
```

- [ ] Define `CoverageEvidence(stage, candidate_lines_covered, candidate_lines_total, candidate_branches_covered, candidate_branches_total, report_sha256, corpus_sha256, tool_digest)` and the other records. `TaskSpec`, `ExecutionEvidence`, `RunManifest` include task/benchmark version, C standard, prompt, entrypoint, contract, functional/security/fuzz/static/coverage specs, limits, CWE IDs, difficulty, split, source date, license and content digests.
- [ ] Define aggregation: `skipped/unavailable/oracle_error/infrastructure_error` never equal fail; infrastructure errors retry to a fixed terminal `n`; exhausted infra attempts remain a reported missing outcome and make the run incomplete. Candidate timeouts are failures only when the sandbox and oracle completed normally.
- [ ] Define three immutable manifest states: `draft` (proposal/tasks/arms), signed `preflight amendment` (capability, worker count, timeouts, stop-loss), and `sealed run manifest` referencing both digests. Candidate generation and evaluation begin only after the sealed digest exists; no manifest is modified in place.
- [ ] Define stages and failure semantics in `docs/safec/architecture.md`; freeze official repository URL, LICENSE path, audited revision and reuse boundary for CWEval, LiveCodeBench, MultiPL-E, SandboxFusion and future trainer adapters. Do not import their runtime types or data without a separate license decision.
- [ ] Run `/Users/simon/miniforge3/bin/python -m unittest tests.test_safec_contracts -v`; commit `feat: define SafeC evidence contracts`.

### Task 2: Add reproducible local and remote capability manifests

**Files:** Create `scripts/safec_remote_inventory.sh`, `src/safec/capabilities.py`, `tests/test_safec_capabilities.py`, `configs/safec/hosts.yaml.example`.

- [ ] Write RED parser tests for OS/arch/CPU/RAM, GPU/driver/compute capability, Python environments, compiler/sanitizer/static/sandbox/container tools, service model/version, disk and capability digest.
- [ ] Make the inventory script read-only and JSON-producing. It must never install/start/stop software and must return `available:false` for missing clang, clang-tidy, cppcheck, container runtime or trainer packages.
- [ ] Add a local inventory path using the same schema. Record `NO_PROXY` handling and remote vLLM health/model/version/config in `RunManifest`. Save a redacted immutable inventory JSON, command manifest and SHA-256 under the run's local evidence directory; link it from the audit/report so humans can replay the facts.
- [ ] Add a preflight policy:

```python
def e0_ready(caps: HostCapabilities) -> tuple[bool, list[str]]:
    # require Linux, GCC or Clang, ASan+UBSan probe, static tools,
    # verified sandbox backend, disk threshold and exact worker protocol version
```

- [ ] Run focused tests, then execute the inventory script read-only against the configured host. Unit tests use temporary fixtures; the real audit writes a redacted immutable JSON/command manifest/digest into the local run evidence store (ignored artifact, referenced by final report), not Git.
- [ ] Commit `feat: inventory SafeC execution hosts`.

### Task 3: Store every generated sample and resume safely

**Files:** Create `src/safec/candidate_store.py`, `src/safec/ledger.py`, `src/safec/generation.py`, `tests/test_safec_candidate_store.py`, `tests/test_safec_ledger.py`, `tests/test_safec_generation.py`; modify `src/generate.py` narrowly.

- [ ] Write RED tests showing current `generate_one()` loses `choices[1:]`, enforcing the E0 rule “four seeds × one request × `n=1` = four samples/task,” and proving retry/resume never overwrites a completed candidate.
- [ ] Preserve legacy output while exposing `request_completions(..., seed, n)` that returns the complete provider response. E0 calls it once per seed with `n=1`; generic multi-choice support remains tested but is not combined with the E0 seed loop.
- [ ] Store each sample at `results/safec/<run>/candidates/<model>/<task>/sample-NNN/` with raw response, extracted source and generation metadata/hashes.
- [ ] Implement SQLite ledger tables `jobs`, `attempts`, `artifacts` with idempotency key `run+model+task+sample`, lease expiry, retry count and terminal status.
- [ ] Validate remote returned model ID and record vLLM version/service capability digest. Set `NO_PROXY=REMOTE_VLLM_HOST` in the experiment client without mutating global shell state.
- [ ] Run focused tests and legacy generation tests; commit `feat: persist resumable SafeC generations`.

### Task 4: Convert the evaluator into staged and coverage evidence

**Files:** Create `src/safec/executor.py`, `tests/test_safec_executor.py`; modify `src/quality_c.py` to expose the bounded process primitive while preserving its alias/tests.

- [ ] Write RED tests for compile error, functional failure, security failure, ASan OOB, UBSan overflow, LSan leak, fuzz timeout, oracle error, infrastructure error, and candidate-only line/branch coverage parsing/merging for all three corpora.
- [ ] Compile candidate source as an object and link separately with reviewed functional, security and fuzz drivers. Never concatenate untrusted source into a privileged worker program.
- [ ] Build matrices: normal build runs functional; coverage build replays functional/security/fuzz corpora; ASan+UBSan+LSan build replays all three corpora. `lsan_pass` is an explicit stage and is mandatory because leak remains an E0 label. `fuzz_pass` means the frozen fuzz corpus completed on the sanitizer build with no sanitizer/LSan finding, crash or candidate timeout.
- [ ] Return `ExecutionEvidence` with stage command digest, compiler/version/flags, coverage evidence, bounded stdout/stderr, return code, duration, resource usage and artifact hashes.
- [ ] Preserve minimal environment, rlimits, process-group cleanup and caps from `src/quality_c.py:135-300`.
- [ ] Gate expensive stages by compile and functional status for the primary metric, while optionally recording non-reward diagnostic stages. Do not collapse evidence to a scalar.
- [ ] Run `tests.test_safec_executor` and `tests.test_quality_c`; commit `feat: emit staged SafeC execution evidence`.

### Task 5: Revise and freeze the source proposal before pilot design

**Files:** Modify `plan/大模型写C代码调研与研究提案_20260810.md`; add a dated change log and proposal digest.

- [ ] Replace “空白确认/动态真值/零成本/完美验证器” with the qualified primary-source findings.
- [ ] Add REAL, Themis, Amazon SAST-GRPO, CWEval-ASan and Ruff pass-gated RLVR; correct CWEval venue, Dai venue/subset percentages, MultiPL-E and MISRA claims.
- [ ] Rewrite RQ/contributions so E0/E1 tests benchmark/oracle claims; learned-proxy superiority appears only in a future RL experiment that includes that baseline.
- [ ] Link the audit/plan, add `修订日期：2026-08-12`, freeze the proposal SHA-256 in the E0 manifest before any pilot candidate generation.
- [ ] Have a citation/spec reviewer compare every edited claim to audit URLs; commit `docs: revise SafeC proposal after primary-source audit`.

### Task 6: Add pinned static-analysis profiles

**Files:** Create `configs/safec/static-cert-c-v1.yaml`, `src/safec/static_analysis.py`, `tests/test_safec_static_analysis.py`, fake-tool fixtures.

- [ ] Write RED tests for tool absence, timeout, malformed output, duplicate findings, source containment and deterministic fingerprints.
- [ ] Pin clang-tidy `cert-*`/`bugprone-*` and cppcheck warning/style/performance/portability; normalize findings to tool/rule/family/severity/location/message/fingerprint.
- [ ] Record executable realpath, version, profile hash and complete/failure status. Missing tools mean `unavailable`, never clean.
- [ ] Analyze only candidate source. Name the signal `static_profile_clean`; never emit `MISRA compliant` or `CERT compliant`.
- [ ] Run fake-tool tests. Remote E0 preflight must remain blocked until real clang-tidy/cppcheck are provisioned in a separately approved environment change.
- [ ] Commit `feat: add versioned SafeC static signals`.

### Task 7: Provision and lock the remote E0 environment

**Files:** Create `scripts/safec_remote_provision.sh`, `tests/test_safec_remote_provision.py`, `docs/safec/remote-provisioning.md`.

- [ ] Write RED dry-run tests. Default output must list exact apt/conda/file/service changes and rollback commands without changing remote state.
- [ ] Under the global approval gate, provision pinned clang/clang-tidy/cppcheck, coverage tool, Python worker environment and only the selected sandbox prerequisite. Do not modify the existing `vllm` env.
- [ ] Resolve the vLLM exposure gate by binding to loopback/Tailscale-only or verifying an explicit ACL/firewall rule; record before/after listen addresses and health. Never silently stop the service.
- [ ] Pin package versions and hashes in a capability manifest. Rollback removes only plan-owned worker environment/bundles. A security-improving vLLM bind/ACL change is not automatically reverted to an unsafe exposure; rollback requires a separate explicit decision.
- [ ] If approval is denied or provisioning verification fails, record STOP and do not proceed to sandbox/candidate execution.
- [ ] Commit `ops: define SafeC remote provisioning` before any approved application; commit resulting version manifest separately after verification.

### Task 8: Validate the selected remote sandbox backend

**Files:** Create `src/safec/sandbox.py`, `tests/test_safec_sandbox.py`, `scripts/safec_sandbox_probe.sh`, `docs/safec/remote-sandbox-decision.md`.

- [ ] Write RED tests for read-only task bundle, writable per-job temp, no network, non-root identity, CPU/RAM/PID/FD/wall limits, descendant cleanup and artifact allowlist.
- [ ] Define a minimal backend interface, then probe bubblewrap/cgroup under the global approval gate. Implement only `BubblewrapBackend` if it passes; if it fails, STOP and request a separate approved OCI/E2B decision rather than prebuilding both backends. Never fall back to an unsandboxed subprocess.
- [ ] Add unsafe canaries for network access, parent-path read, fork bomb and lingering descendant. All must be contained before candidate code is accepted.
- [ ] Commit `feat: verify SafeC remote isolation` only with an explicit PASS/STOP decision document.

### Task 9: Deploy a loopback-only remote evaluator API

**Files:** Create `src/safec/worker_api.py`, `src/safec/worker_client.py`, `scripts/safec_deploy_worker.sh`, `tests/test_safec_worker_api.py`, `tests/test_safec_worker_client.py`.

- [ ] Write RED contract tests for `/v1/capabilities`, `/v1/evaluate`, `/v1/evaluate/batch`, protocol mismatch, request digest, idempotent cache and bounded batch size.
- [ ] Use a pinned minimal ASGI runtime in the plan-owned Python environment. Bind to remote `localhost`; client connects via SSH forwarding. Run as the unprivileged `simon` user with PID/log files under the commit-addressed worker directory; define start, health, crash recovery, stop and cleanup commands. No model key or vLLM environment is visible inside jobs.
- [ ] Deploy only a Git-clean, commit-addressed bundle to `/home/simon/CodingAgent-evaluator/<commit>/`; exclude `.git`, configs with secrets, generated/results and training credentials. Record bundle digest.
- [ ] Cache by candidate, task/oracle bundle, evaluator commit/bundle, toolchain/capability, sandbox profile, resource limits, stage policy and complete compile/coverage configuration digests; return immutable evidence, not reward.
- [ ] Make deploy script dry-run by default and require `--apply` for remote writes. Actual application requires the user’s approval because it creates remote files/process state.
- [ ] Integration-test with safe/unsafe fixtures over an ephemeral SSH tunnel; commit `feat: add SafeC remote evaluator protocol`.

### Task 10: Build and calibrate the 10-task pilot

**Files:** Create `configs/safec/pilot.yaml`, `data/c_algosafe/v1/`, `tests/test_safec_pilot_data.py`, `docs/safec/pilot-audit.md`.

- [ ] Add exactly ten tasks covering capacity-safe copy, offset+length arithmetic, checked integer parse, aliasing/zero length, dimension multiplication, bounded RLE, empty-span binary search, overflow-safe average, allocation ownership and adjacency capacity.
- [ ] Every task states valid/invalid behavior, ownership, overflow policy, CWE family, source/date/difficulty/license and all driver digests.
- [ ] Select one safe reference/task using functional/contract review before running static tools; do not preselect for profile cleanliness. Add at least three unsafe mutants/task (>=30 total), with every represented family having >=5 mutants. Record expected detectable stage/family. Enable LSan for leak-labelled mutants or exclude leak before freezing E0 labels.
- [ ] Two reviewers independently complete a fixed adjudication form for safe references, mutant defect/family and static findings; resolve disagreements before freezing task/oracle digests. `pilot-audit.md` records reviewer IDs, freeze time and decisions.
- [ ] Adopt CWEval-style separate functionality/security oracles and unsafe-exemplar calibration; add fixed-seed fuzz and Themis-style oracle-error accounting.
- [ ] Require 10/10 safe references to pass functional/security/sanitizer/fuzz; static findings are independently adjudicated and may be false positives. Require >=30 mutants and record each miss without post-hoc expectation edits.
- [ ] Commit `data: add calibrated SafeC pilot`.

### Task 11: Compute reproducible E0 statistics

**Files:** Create `src/safec/metrics.py`, `tests/test_safec_metrics.py`.

- [ ] Write RED tests proving functional failures cannot count as joint success and infrastructure failures are excluded with reported denominators.
- [ ] Implement Compile@k, Functional@k, FuncSec@k, Static@k, J@k and unbiased pass@k when `n>=k`; otherwise return unavailable.
- [ ] E0 is descriptive calibration: report 2×2 counts and AUROC only when each class has at least 10 candidates; otherwise mark unavailable. Defer inferential cluster-bootstrap CI/risk-ratio claims to the preregistered 100-task E1 plan.
- [ ] Aggregate headline rates macro by task; also report sample-weighted rates separately. Infrastructure retries replenish the fixed n=4; exhausted retries make the run incomplete rather than changing denominators.
- [ ] Report per-family oracle recall, static false positives, infra-failure rate, median/p95 latency and remote cache hit rate.
- [ ] Report per-stage candidate-source line/branch coverage as covered/total for functional/security/fuzz, plus the union, stratified by safe references, mutants and model candidates.
- [ ] Commit `feat: compute SafeC joint metrics`.

### Task 12: Orchestrate an immutable local–remote E0 run

**Files:** Create `src/safec/cli.py`, `tests/test_safec_cli.py`; modify `src/run_context.py` and reuse the narrow no-replace publisher from `src/evaluate.py` without changing legacy bytes.

- [ ] Write RED lifecycle tests for `preflight`, `generate`, `evaluate`, `aggregate`, `all`, resume, dirty worktree, unsafe IDs, incomplete evidence and publication races.
- [ ] Parent-only publication must snapshot manifest, task/oracle bundles, host capability, remote bundle digest, candidates, evidence and tool versions. Workers never write final indices.
- [ ] Add bounded `--generation-workers` and `--evaluation-workers`; preserve deterministic ordering by model/task/sample.
- [ ] Run focused suites plus `python -m unittest discover -s tests -v`. Verify frozen `generated/` and root baseline hashes are unchanged.
- [ ] Commit `feat: orchestrate SafeC local remote experiments`.

### Task 13: Freeze throughput stop-loss before model evaluation

**Files:** Create `docs/safec/e0-performance-preflight.md` and a signed preflight amendment; seal a new immutable run manifest referencing draft+amendment digests.

- [ ] Benchmark one worker on safe references only: per-stage median/p95 CPU, RAM and latency. Derive worker count from remote 10-core/62 GiB peaks and calculate the E0/E1 stop-loss.
- [ ] Commit the measured worker count, retry budget, per-stage timeouts and total stop-loss with capability/task/oracle digests before evaluating any model candidate.
- [ ] If the stop-loss is infeasible, record NARROW/STOP and do not inspect model outputs.

### Task 14: Run E0 and decide

**Files:** Create `docs/safec/e0-results.md`; modify `docs/safec/pilot-audit.md` and `HANDOVER.md`.

- [ ] In a clean disposable worktree, use the global approval gate for deployment/evaluation, then run preflight and a new unique E0 run ID.
- [ ] Apply gates:

```text
remote capability and sandbox PASS
10/10 manually adjudicated safe references functional/security/ASan/UBSan/LSan/fuzz pass
static tools available and pinned
union-oracle unsafe-mutant recall >=90% overall
union-oracle recall for each represented family >=80%; stage × family recall is descriptive only
static false-positive task rate = safe references with >=1 adjudicated false finding / 10 <=10%
among the 40 model candidates: >=10 PASS and >=10 FAIL for the dynamic composite, and independently for static-profile status; otherwise NARROW/redesign
infrastructure-failure rate <=1% after retry
measured throughput meets the preregistered stop-loss derived above
zero overwrite/hash mismatch/unresolved oracle ambiguity
```

- [ ] Record `GO`, `NARROW` or `STOP`, exact numerators/denominators, misses, remote configuration and estimated 100-task cost. Do not override a failed gate with narrative judgment.
- [ ] Commit `docs: record SafeC E0 decision`.

### Task 15: Write the E1 scale plan and benchmark card

**Files:** Create a dated E1 plan and `docs/safec/benchmark-card.md`.

- [ ] Only if E0 is GO, plan 100-task strata, temporal split, licenses, contamination controls, model/prompt matched arms, n/k, seeds, compute arithmetic, human audit and stop-loss thresholds.
- [ ] Document outcome-oracle coverage, sanitizer/static blind spots and the restricted MultiPL-E license boundary.
- [ ] Keep E1 framework-free. Pin official framework repository revisions/licenses in the architecture decision. After E1 signal review, write a separate RL feasibility plan using a thin synchronous TRL adapter first; if claiming superiority to a learned proxy, include a matched learned-proxy baseline.
- [ ] RL hardware gate: stop the 7B vLLM before training; use a separate locked FP16/QLoRA environment; allow 1.5B feasibility on 2080 Ti; require >=24 GiB GPU or redesign before 3B/formal GRPO.

## Final verification

```bash
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -v
python3 -m py_compile src/*.py src/safec/*.py tests/*.py
git diff --check
git status --short
```

Review the implementation against the four primary-source corrections: no “empty-field confirmed,” no sanitizer safety proof, no full MISRA/CERT claim, and no infrastructure failure counted as model failure.

Before every commit inspect only the scoped diff, preserve unrelated user changes, run the task-focused tests first, and broaden only where the shared surface changed. STOP branches commit the decision/evidence document but do not claim downstream completion.
