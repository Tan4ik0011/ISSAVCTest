# PolyBench: compiler feedback and generator tools

Separate calibration implementation; existing campaigns and their protocols were preserved.

## Implemented

- Compiler diagnostics are collected before the first model call using the isolated runner and existing strict arithmetic flags. Reports are restricted to the target kernel; source access observations are distinguished from proven dependencies.
- The first action must state a model hypothesis. It is explicitly unverified.
- The model can request source-derived transformations, submit a returned proposal ID for native checking, write its own replacement, or finish. Proposals are not supplied before the explicit request and are not accepted without checking.
- Action schemas constrain syntax and available proposal IDs, not the mathematical transformation. All model responses consume the call budget, including malformed and duplicate responses.
- Per-case limits: six model calls, three tool actions, two full native checks, 48,000 tokens, 900 seconds; context 24,576. This is a separate calibration protocol, not a change to the frozen comparison.

Implementation: `eval/polybench_tools_v3.py`, `eval/polybench_action_schema.py`, and `eval/polybench_qwen_campaign_v32.py`. Earlier debugging versions and artifacts remain available.

## Observed live result

Latest pilot: `work/polybench-qwen-tools-v32-20261113`, case `2mm`.

Qwen successfully submitted its hypothesis and requested `list_transformations`. The program returned a real source-derived proposal. Qwen then selected its own code generation rather than `check_generated`: a duplicate, a truncated answer, and an invalid replacement/reason were rejected. It finished without a full native check.

- Model calls: 6; recorded tokens: 23,199.
- Tool actions: 3; full candidate checks: 0.
- Correctness, useful SIMD, confirmed speedups: no newly verified candidate at any stage.
- Wall time: approximately 266 seconds.

Thus the live pilot validates diagnostic delivery and the list request, but not a completed model-selected generated-candidate check or an optimization success. The dispatch of an exact returned proposal ID through native checking is covered by a mocked integration regression, not claimed as a live Qwen result.

Two earlier format-debugging protocols are retained. Across these and the latest pilot, 19 requests were reserved: 18 completed requests account for 63,187 tokens, and one interrupted request has unknown token cost. That reservation remains spent and is not silently retried. Details: `work/polybench-qwen-tools-v32-20261113/accounting.json`.

After the pilot, schema string bounds were tightened and verified locally; this final adjustment has not received an additional live pilot. No further workloads were launched.

## Verification

31 targeted pytest tests passed. Scoped Ruff passed with the existing package-name baseline excluded explicitly using `--ignore N999`. Numerical verification was not weakened. No large comparative campaign was started.
