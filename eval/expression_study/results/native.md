# Native fission/FP validation

Protocol: `fission-expression-native-validation-v1`
Matrix SHA-256: `f4f53078cb9324d7cc2487e3364575b0ff5cedcaba5afe593aeea785cc23f0eb`
Report SHA-256: `37c76d01e093e084f4c5411f5ad749200ea5094818f6ce631364c524f7dd902e`
Compiler: `Debian clang version 14.0.6`
Objdump: `GNU objdump (GNU Binutils for Debian) 2.40`

Correctness uses exact existing harness comparisons with `-ffp-contract=off`. SIMD evidence is compile-only. Timing and speedup are excluded.

## Differential correctness

| Case | Certificate | Differential | Boundary arguments |
|---|---|---|---:|
| `restrict_independent_a` | verified | verified | 16 |
| `restrict_independent_b` | verified | verified | 16 |
| `restrict_read_after_write` | verified | verified | 16 |
| `alias_independent` | unknown | mismatch | 19 |
| `alias_read_after_write` | unknown | mismatch | 19 |
| `reordered_read_after_write` | rejected | mismatch | 16 |
| `changed_iteration_domain` | unknown | mismatch | 16 |
| `changed_fp_expression` | unknown | mismatch | 16 |

Certificate-verified cases with a differential mismatch: **0**.

## SIMD evidence

Resolved vectorized fixed-bound expressions: **2**.
Confirmed SIMD-loss mutations: **2**.

| Evidence | Transition | Count |
|---|---|---:|
| paired corpus provenance | unknown | 12 |
| fixed-bound mutation | generated | 2 |
| fixed-bound mutation | confirmed | 2 |
| fixed-bound mutation | partial | 0 |
| fixed-bound mutation | not_confirmed | 0 |
| fixed-bound mutation | unknown | 0 |

## Limitations

- Eight synthetic source pairs are smoke evidence, not a statistical corpus.
- Differential testing covers bounded inputs and is not a formal proof.
- Mixed vector-body/scalar-epilogue provenance remains unknown by design.
- Timing and speedup fields are discarded; no performance claim is made.
