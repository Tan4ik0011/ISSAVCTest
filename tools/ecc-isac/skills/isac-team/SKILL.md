---
name: isac-team
description: Coordinate ISAC explorer, developer, and reviewer agents for a substantial feature, investigation, or review with independent work.
license: MIT
metadata:
  origin: ECC-inspired ISAC adaptation
---

# ISAC agent team

Use this workflow in the ISAC project when independent investigation,
implementation, or review would materially help the requested task. Keep a small,
sequential change in the main agent. Use the available collaboration tools and
preserve current runtime permissions and model preferences.

Project roles are in `.codex/agents/`:

- `isac_explorer`: trace the relevant code and return evidence and change boundaries.
- `isac_developer`: implement a bounded change in explicitly assigned files.
- `isac_reviewer`: inspect correctness, numeric guarantees, API behavior, isolation,
  and missing regression coverage without editing files.

Give each agent the question, relevant context, expected result, and file ownership.
If the collaboration interface cannot select a named role directly, read the role's
TOML file and include its `developer_instructions` in the delegated task. Use at most
three active subagents. Do not assign concurrent edits to the same files.

The main agent combines findings, resolves disagreements against code and evidence,
and validates the final change with `isac-verification`. For numeric work, separate
correctness, compiler SIMD evidence, and performance results. Do not treat the
number of agents or the ECC label as evidence that a change is correct.
