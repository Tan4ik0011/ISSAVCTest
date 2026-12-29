# ISAC development

This repository is `hpc-kernel-analyzer`: a Python/FastAPI application with libclang
analysis and isolated C++ benchmarking. The frontend is `index.html`. Use the current
source and tests to determine behavior; old research results are evidence for their
recorded revisions, not guarantees about the current code.

## ECC workflows and agents

The selected ECC package lives in `tools/ecc-isac` and is installed as
`ecc-isac@isac-local`. Use its skills when they match the task. Project-specific
`isac-verification` and these instructions take precedence over generic ECC examples.

For a substantial task with independent work, delegate bounded subtasks to
`isac_explorer`, `isac_developer`, and `isac_reviewer` in `.codex/agents/`. Assign file
ownership and have the main agent integrate and verify the result. Use one agent
for a small or strictly sequential task. Roles inherit the current model settings.

## Verification and numerical contracts

- Use existing pytest harnesses and targeted regression tests through
  `tools/ecc-checks/.venv/Scripts/python.exe`. Ruff follows `pyproject.toml`; the
  local executable is `tools/ecc-checks/.venv/Scripts/ruff.exe`. Exclude `N999`
  explicitly for the existing `Backend` package naming baseline and report that
  exclusion separately from findings introduced by the task.
- Select checks appropriate to the actual change. Generic ECC coverage targets,
  npm commands, CMake/GoogleTest examples, and checkpoint commits are not ISAC
  requirements. Add a meaningful regression when behavior changes; do not add tests
  that only reproduce a reversible documentation or configuration edit.
- Preserve C++17 interfaces and exact FP contracts. Keep FMA/fast-math, stronger
  restrict/aliasing assumptions, loop-carried dependences, and reordering under
  the project's existing verification rules.
- Report correctness, emitted SIMD, and measured speedup separately. Use the
  existing isolated runner for native execution and benchmarks.
- Preserve unrelated user changes. Commit, publish, or run live Qwen/benchmark
  workloads when the user's current task authorizes them. Existing authorization
  applies to routine local verification; generic skill checklists do not create
  additional approval requirements.

Setup and maintenance: `docs/ECC_SETUP.md`.
