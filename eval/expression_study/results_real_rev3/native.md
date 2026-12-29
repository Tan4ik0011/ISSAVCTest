# Native fission/FP validation

Protocol: `fission-expression-native-validation-v1`
Matrix SHA-256: `d8b11cfae8eeb9a397f119e218351432cb07adc0ce767bd25f0f437e035e89e5`
Report SHA-256: `d7d136a2d4463b8e0c5d4b17ab8e06ab65a7061070d49082cdbae9683b72ee9b`
Compiler: `Debian clang version 14.0.6`
Objdump: `GNU objdump (GNU Binutils for Debian) 2.40`

Correctness uses exact existing BenchmarkEngine comparison with `-ffp-contract=off`. SIMD evidence is compile-only. Timing and speedup are excluded.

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
| `tsvc_vpvtv_vpvpv_safe` | verified | verified | 16 |
| `tsvc_vpv_vtv_safe` | verified | verified | 16 |
| `tsvc_vpvtv_vpv_raw_safe` | verified | verified | 16 |
| `tsvc_vpvpv_vtv_safe` | verified | verified | 16 |
| `tsvc_vtv_vpvpv_safe` | verified | verified | 16 |
| `tsvc_vpvtv_vtv_safe` | verified | verified | 16 |
| `tsvc_vpvtv_vpv_reversed` | rejected | mismatch | 16 |
| `tsvc_vpvtv_vpvpv_alias` | unknown | mismatch | 19 |
| `tsvc_vpvtv_vpvpv_changed_expression` | unknown | mismatch | 16 |
| `tsvc_vpvtv_vpvpv_changed_domain` | unknown | mismatch | 16 |
| `tsvc_s1244_split` | unknown | mismatch | 16 |
| `tsvc_s2251_split` | unknown | mismatch | 16 |
| `tsvc_s252_split` | unknown | mismatch | 16 |
| `tsvc_s281_split` | unknown | mismatch | 16 |
| `tsvc_s1281_split` | unknown | mismatch | 16 |
| `tsvc_s258_split` | unknown | mismatch | 56 |

Certificate-verified cases with a differential mismatch: **0**.

## Independent source-semantics evaluation

Labels are single-agent source review, not human annotation. Certificate and bounded differential outcomes are scored separately.

| Scope | Method | Cases | False verified | False rejected | Missed verified | Decisive coverage | Decisive accuracy | End-to-end accuracy |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| all | certificate | 24 | 0 | 0 | 0 | 0.458 | 1.000 | 0.458 |
| all | differential | 24 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| blinded | certificate | 16 | 0 | 0 | 0 | 0.438 | 1.000 | 0.438 |
| blinded | differential | 16 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 |

## SIMD evidence

Resolved vectorized fixed-bound expressions: **2**.
Confirmed SIMD-loss mutations: **2**.

| Evidence | Transition | Count |
|---|---|---:|
| paired corpus provenance | unknown | 38 |
| fixed-bound mutation | generated | 2 |
| fixed-bound mutation | confirmed | 2 |
| fixed-bound mutation | partial | 0 |
| fixed-bound mutation | not_confirmed | 0 |
| fixed-bound mutation | unknown | 0 |

## Limitations

- Source labels are a single-agent semantics review, not human annotation.
- Sixteen blinded TSVC-derived cases are reported separately from eight retrospectively labeled synthetic cases.
- Differential testing covers bounded inputs and is not a formal proof.
- Mixed vector-body/scalar-epilogue provenance remains unknown by design.
- Timing and speedup fields are discarded; no performance claim is made.
