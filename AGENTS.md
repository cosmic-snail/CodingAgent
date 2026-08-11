# Context Efficiency

- Every search, read, or tool call must answer a specific unresolved question. If there is no material uncertainty, do not gather more context.

- Match effort to task scope. Do not turn a simple task into a repository audit. For example, when asked to commit existing Git changes, normally inspect the relevant status/diff and commit; do not first read unrelated files or run repo-wide tests, linters, or checks unless the task, changed code, or project instructions specifically require them.

- Use progressive evidence: existing evidence → exact local search → adjacent code/tests → cross-module search → repo-wide search → external docs/MCP/web. Escalate only when the previous level is insufficient.

- Search before reading. Prefer `rg`, `fd`, `ast-grep`, `jq`/`yq`, and targeted `git` queries. Constrain by symbol, path, glob, field, or line range; read only the smallest relevant section.

- Stop exploring when additional evidence is unlikely to change the implementation or validation decision. Do not retrieve evidence already established.

- Validate progressively: targeted check/test first; broaden only when it fails, shared behavior changed, blast radius is broad, or project instructions require it.
