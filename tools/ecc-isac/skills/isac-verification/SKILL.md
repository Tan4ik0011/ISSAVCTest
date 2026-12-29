---
name: isac-verification
description: Verify an ISAC behavior change with targeted pytest, Ruff, and relevant Docker or numeric evidence before reporting completion.
license: MIT
metadata:
  origin: ECC-inspired ISAC adaptation
---

# ISAC verification

Apply this workflow in a checkout whose `pyproject.toml` identifies
`hpc-kernel-analyzer`. Read its `AGENTS.md` and the current diff. Check the behavior
changed by the task; distinguish existing dirty files and baseline failures from
the task's changes. Documentation or configuration-only changes need the relevant
parser or discovery check, not a full application test run.

## Python and API changes

Use the project's existing pytest fixtures. On this Windows host, the separate
Python 3.11 check environment installs `requirements-dev.txt` plus Ruff:

```powershell
& '.\tools\ecc-checks\.venv\Scripts\python.exe' -m pytest tests/test_affected_module.py -q -p no:cacheprovider
```

Replace the sample path with the actual affected tests. Use a focused regression
for changed behavior and broaden only when the impact warrants it. Keep `live_eval`
excluded unless the user's task requires a configured model and runner. A skipped
compiler-dependent test is not evidence of numeric correctness.

Ruff is installed separately from the application dependencies:

```powershell
& '.\tools\ecc-checks\.venv\Scripts\ruff.exe' check --ignore N999 Backend/affected_file.py
```

Use paths from the task's diff and the existing Ruff settings in `pyproject.toml`.
`N999` is excluded explicitly because the existing public package name is `Backend`;
keep that naming baseline separate from lint findings introduced by the task.
Apply fixes deliberately. Coverage targets in upstream ECC examples are guidance;
ISAC has no newly introduced global 80-percent gate. Record unavailable type checks
honestly rather than installing or substituting a different tool silently.

## C++ analysis and numeric changes

Use existing AST, discovery, generation, dependence, compiler-report, and runner
regressions relevant to the changed path. Preserve C++17 signatures, exact FP,
operation ordering, aliasing, loop-carried dependences, bounds, and non-finite inputs.
Do not add FMA, fast-math, stronger restrict assumptions, or weaker verification to
obtain a passing result. Keep numerical correctness, emitted SIMD, and measured
speedup as separate claims. Native execution uses the existing isolated harness.

The project's `work/tsvc151-20261011/run_tests.ps1` demonstrates the existing Docker
test-dependency mounts. Read it when Linux/compiler behavior requires that harness;
choose the relevant tests instead of automatically running the whole study.

## Docker or UI integration changes

```powershell
docker compose config --quiet
curl.exe --noproxy '*' --fail --silent --show-error http://127.0.0.1:8002/api/health
```

Run the applicable check. Validate Compose without replacing the running containers.
Use the available browser tools for changed user flows. Rebuild/restart a service
when the requested change requires it, after checking for active work.

Report what passed, failed, skipped, or was not run, with the tested behavior and
remaining limitations. Passing lint or an API health check does not establish
numerical correctness or benchmark performance.
