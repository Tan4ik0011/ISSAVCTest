# Fission/FP expression certificate: experimental matrix

Protocol: `fission-expression-matrix-v1`
Corpus SHA-256: `c3d2eaa5dad9d2fda373d903f1a00c27abbf27b71075512bca122c21a95ff39b`
Implementation SHA-256: `5f4d560d090b298524538cfdd4c866993d43a276abb7272dc90e568c9dd88022`
Report SHA-256: `f4f53078cb9324d7cc2487e3364575b0ff5cedcaba5afe593aeea785cc23f0eb`
Native evidence: **available**

Reference labels are automatic full-certificate outputs, not manual ground truth. Whole source families were assigned before certificates were evaluated.

## Certificate outcomes

| Split | Cases | Verified | Rejected | Unknown |
|---|---:|---:|---:|---:|
| development | 7 | 3 | 1 | 3 |
| holdout | 1 | 0 | 0 | 1 |

## Baselines and ablations

False verified means an arm accepts a case that the full automatic certificate does not verify. It is a relative safety diagnostic, not human-labelled accuracy.

### development

| Arm | Verified | Unknown | Agreement | False verified | Missed verified |
|---|---:|---:|---:|---:|---:|
| `order_only_baseline` | 4 | 2 | 0.857 | 1 | 0 |
| `fp_trace_only_baseline` | 3 | 4 | 0.857 | 0 | 0 |
| `ablation_without_fp_trace` | 4 | 2 | 0.857 | 1 | 0 |
| `ablation_without_dependence_order` | 3 | 4 | 0.857 | 0 | 0 |
| `full_certificate` | 3 | 3 | 1.000 | 0 | 0 |

### holdout

| Arm | Verified | Unknown | Agreement | False verified | Missed verified |
|---|---:|---:|---:|---:|---:|
| `order_only_baseline` | 1 | 0 | 0.000 | 1 | 0 |
| `fp_trace_only_baseline` | 0 | 1 | 1.000 | 0 | 0 |
| `ablation_without_fp_trace` | 1 | 0 | 0.000 | 1 | 0 |
| `ablation_without_dependence_order` | 0 | 1 | 1.000 | 0 | 0 |
| `full_certificate` | 0 | 1 | 1.000 | 0 | 0 |

## Hold-out cases

| Case | Family | Certificate | SIMD evidence |
|---|---|---|---|
| `alias_independent` | `unproven_alias_independent` | unknown | unknown |

## Limitations

- Reference labels are automatic full-certificate outputs, not human ground truth.
- Synthetic smoke corpus; no claim of corpus-scale statistical significance.
- Correctness, emitted SIMD and measured speedup are separate evidence classes.
- Native SIMD rows remain unknown when the Clang/ELF toolchain is unavailable.
