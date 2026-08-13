# Portable experiment kernel acceptance

The `general_c/v1` compatibility acceptance test freezes the Phase-0 baseline
without running generated C binaries, recompiling code, calling the remote
evaluator, or contacting a trainer.

## Frozen evidence

- Tasks: 12 JSONL records and 73 functional cases.
- Frozen result summary: Compile@1 = 12/12, Functional@1 = 12/12, and
  TestPassRate = 73/73 (all `1.0`).
- Baseline `generated/*/code.c` manifest: 12 files, asserted before and after
  every acceptance-test method. The committed
  [`general_c_baseline_v0_1.json`](../tests/fixtures/general_c_baseline_v0_1.json)
  fixture also pins the canonical evidence checkout, source commit, and exact
  SHA-256 values for `results/summary.json` and `results/results.csv`.

| Task | SHA-256 of `code.c` |
| --- | --- |
| c001_max_of | `4f494aeacfe2d09ec3803a81c7ee1699079efb397503eca4a3531e9e972e3ee9` |
| c002_array_sum | `d4147dbc2400e2c33a7758fda3410a5d8010c663e61f6e62845044628dab00d6` |
| c003_is_even | `3009cea38b3327f3c3f0298284435c5e10b0c5b50a7ba85bf8009c0fee6f502e` |
| c004_clamp | `54d8798fbea5b5cba6e513384211e85326486e790349ec2a952a00a916a47fed` |
| c005_count_positive | `c0a23ed0fa6302da7166c1457e4e37f03c522531b9c42c2295e0615c5da661d4` |
| c006_counter_tick | `6c05afc89d64367b86b850be92991c7f30fc63d44cf03c89390d0e801e1266e9` |
| c007_factorial | `5c318c948feada7dfaf15e9898d550ba8937d31f45e4d9ad528d3c6a15250555` |
| c008_all_true | `8b4bc3fd6fd2defc8e3c7b53c3d2a3e100e708798ff07aeb39b4f5c9406d23d9` |
| c009_fsm_toggle | `1a358505222f7bd9f17618ea95bd449e210c5308905bacae9895b5409d116c0d` |
| c010_io_map | `455c1c618624d9c01e5d5f5e808acf23e724bd5d6e6af5ec81604a5e83b805d6` |
| c011_fib | `5a67101e75d8e71061a882d3140ea2696bcfc2793b392f700212bd0eacd12eac` |
| c012_is_prime | `7879e4137467913d420fd0582c567236fde5427faa0e066c59dd5264a6a81462` |

The compatibility source is deliberately not layout-discovered: it must resolve
to the fixture's configured canonical checkout. `GENERAL_C_BASELINE_ROOT` is
only an explicit spelling of that same path; any other root is rejected. The
fixture is read through the pinned Git object
`d8a3b273498c6021ba9fa037881124af61d9f469`, not from a mutable working-tree
file; the checkout need only contain that exact commit, and may advance later.
Ignored baseline artifacts are optional consistency evidence only: all paths
are rejected if any component is a symlink, every digest is checked, and their
device/inode/size/digest are snapshotted before and after each test. No
owner-read-only filesystem claim is made.

The pinned result-file hashes are:

- `results/summary.json`: `a895a2b4907e12ce043f1ddabc5e1e3c4829b192af2dbb1b110a393dab068f96`
- `results/results.csv`: `0d0d1cdac1f1c130d0a6ecaa76109d28d724232f3e027afe221ca784f0e9c4a1`

## Meaning and failure mapping

- Compile@1 is the task average of `compile/pass`.
- Functional@1 is the task average of `functional/pass`.
- TestPassRate is the pooled `passed_tests / total_tests` ratio, not an average
  of per-task rates.
- `compile_error` maps to `compile/fail`.
- `runtime_error`, `timeout`, `wrong_answer`, and `unexpected_output` map to
  `functional/fail` after a successful compile.
- `pass` maps to both `compile/pass` and `functional/pass`.
- A missing or corrupt result must be an `oracle_error` or
  `infrastructure_error`, neither of which is a candidate/model failure.

## Verification commands

```bash
/Users/simon/miniforge3/bin/python -m unittest tests.test_kernel_general_c_compat -v
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -p 'test_kernel_*.py' -v
/Users/simon/miniforge3/bin/python -m unittest discover -s tests -v
/Users/simon/miniforge3/bin/python -m py_compile src/*.py src/experiment_kernel/*.py src/domain_profiles/*.py tests/*.py
git diff --check
git status --short
```

The historical quality timing test can be flaky. If it fails, repeat the
focused compatibility test to distinguish an unrelated timing failure from a
baseline-compatibility regression.

## Limitations and handoff

This proves only local, fixture-based compatibility with frozen General-C
evidence. A real remote evaluator deployment and a real trainer deployment are
not implemented yet. The next implementation stage is SafeC E0 Task 1 under
the approved [SafeC plan](superpowers/plans/2026-08-12-c-algosafe-e0-e1.md);
its remote-activity approval gate remains mandatory.
