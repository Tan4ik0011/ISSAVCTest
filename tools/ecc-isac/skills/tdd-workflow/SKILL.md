---
name: tdd-workflow
description: Use a focused failing pytest regression to implement an ISAC feature or behavioral fix, then verify the result with the existing harness.
license: MIT
metadata:
  origin: ECC
  adaptation: ISAC
---

# TDD for ISAC

Apply when a behavioral change benefits from a reproducible regression, or when the
user explicitly requests TDD. Read project `AGENTS.md` and the affected code/tests.
For a reversible documentation or configuration edit, verify the artifact directly.

Use the existing pytest runner and fixtures. Capture the actual failure that
demonstrates the missing behavior, implement the scoped change, and rerun the
regression and affected tests. Refactor when it improves the requested change and
rerun those checks. Add API or compiler/runner integration checks when the changed
path needs them. Use `isac-verification` for project-specific commands and numeric
contracts.

Validate the intended behavior, not implementation wording. For C++ transformations,
include a meaningful counterexample for affected bounds, dependences, aliasing, or
FP ordering. Preserve exact floating-point and isolation requirements.

Report failure-before/fix-after evidence when available, plus skipped checks and
remaining limits. Apply project coverage requirements if present. Create commits
when the user's task asks for them; this workflow introduces no checkpoint commits
or global coverage threshold.

For broader methodological examples, consult
[the upstream ECC TDD guide](references/ecc-tdd.md). Its JavaScript frameworks,
package-manager scripts, coverage targets, and commit workflow are reference
examples; use the ISAC instructions above for this project.
