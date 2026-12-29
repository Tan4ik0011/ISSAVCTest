# Post-freeze external NPB-CPP hold-out

Protocol: `npb-external-post-freeze-holdout-v1`
Cases: **5**; equivalent: **3**; non-equivalent: **2**.
Certificate outcomes: verified **0**, rejected **0**, unknown **5**.
False verified: **0**; false rejected: **0**.
Decisive coverage: **0.000**; decisive accuracy: **n/a**; Wilson 95 %: **n/a**.
Native: **240** non-alias and **72** alias executions; infrastructure errors **0**.

| Case | Ground truth | Certificate | Replay | Non-alias mismatches | Alias mismatches |
|---|---|---|---|---:|---:|
| `npb_cg_main_zero_q_z_r_p` | equivalent | **unknown** | unknown | 0 | 0 |
| `npb_cg_conj_grad_initialize` | equivalent | **unknown** | unknown | 0 | 0 |
| `npb_cg_conj_grad_update_reversed` | non_equivalent | **unknown** | unknown | 0 | 16 |
| `npb_cg_main_independent_norms` | equivalent | **unknown** | unknown | 0 | 0 |
| `npb_cg_conj_grad_residual_scalar_chain` | non_equivalent | **unknown** | unknown | 36 | 0 |

## Scope

- NPB-CPP was not used to develop the frozen v3 rules; cases and labels are fixed in the runner before execution.
- This is a five-case function/loop-level external hold-out, not broad benchmark generalization and not human-annotated ground truth.
- Native differential evidence compares 64-bit checksums of bit state and remains bounded.
- The real NPB program uses disjoint arrays; the adapter tests only declared identical-base aliases. Shifted overlaps are forbidden and untested.
- Alias executions are counted separately from ordinary non-alias inputs.
- No speedup or runtime-path claim is made.
