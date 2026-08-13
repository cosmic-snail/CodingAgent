# Portable experiment kernel

`ExperimentSpec` contains only portable experiment identities. Deployment URLs,
credentials and observed capabilities live in a separate inventory.

## Current topology

Generation currently runs on the remote vLLM host using the OpenAI-compatible
Qwen2.5-Coder-7B-Instruct service. Evaluation runs on the Mac with Apple Clang
and the repository's reviewed C evaluators. This topology is an operator setup,
not part of a spec or candidate identity.

## Commands

```text
python -m experiment_kernel.cli validate --spec SPEC --inventory INVENTORY
python -m experiment_kernel.cli run --spec SPEC --inventory INVENTORY --artifacts DIR --ledger DB
python -m experiment_kernel.cli resume --run-id ID --inventory INVENTORY --artifacts DIR --ledger DB
```

`validate` parses the spec and inventory and prints the source digest plus the
three logical role bindings. It only reads local declaration files: it does not
call target health, prepare, generation or evaluation methods.

The stock `run` and `resume` commands are intentionally fail-closed. This
initial release does not construct an HTTP target or contact an endpoint. A
host application may provide a reviewed fake/local runtime through the CLI's
runtime-factory seam (used by the tests). A real deployment must first add a
reviewed adapter and require both an explicitly declared matching deployment
receipt digest and an approval-token environment-variable reference; neither
is inferred from a credential value. The only exception is an inventory entry
marked `execution_mode: fake_local` with a loopback endpoint.

## Moving an experiment

1. Keep the same `ExperimentSpec`, task release, generation/evaluation plans,
   seeds and oracle bundle.
2. Write a new inventory that maps the same logical target IDs to the new
   reviewed deployment.
3. Run `validate` locally, then check capability and deployment gates before
   enabling the reviewed adapter.
4. Reuse the artifact store and ledger for a resume, or use new paths for an
   independent migration acceptance run.

Portable identities include the spec, task, candidates, logical requests and
metric policy. Inventory-only observations such as endpoints, capability
revisions and receipt records are deliberately outside those identities.

## Gates and artifacts

Preflight requires a healthy target, the required OS/protocol/features, a
current capability revision, and a deployment receipt matching its bundle.
Failures mean the run must not generate or evaluate; fix the reviewed
deployment or inventory rather than changing the portable experiment.

Artifacts are content-addressed below `ARTIFACTS/sha256/<prefix>/...`. The
SQLite ledger at `LEDGER` records immutable stage jobs, attempts, incomplete
infrastructure failures and publication state. A capability/schema error is a
fail-closed configuration problem; an infrastructure failure is recorded as
incomplete and may be retried under its sealed logical input.

## Cloud boundary and evidence

Cloud providers belong behind an explicit reviewed `ExecutionTarget` adapter.
Do not put a cloud URL, credential, host path, or provider choice in the spec,
candidate, request, metric or artifact identity. Do not add a cloud adapter by
teaching the CLI to make ad-hoc HTTP calls.

Sanitizer, compiler and functional-test evidence are useful observations, but
they are not a proof of safety or absence of undefined behavior.
