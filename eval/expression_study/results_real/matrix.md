# Fission/FP expression certificate: experimental matrix

Protocol: `fission-expression-matrix-v1`
Corpus SHA-256: `1d168cdb14cb5e5aedacbd0ae33701aef8309419237af9a9ec93663ad32a9335`
Implementation SHA-256: `26b93cbe01d242cfa3368f2c457c1605436a6a43f6821cf94055f3687e6ab436`
Report SHA-256: `d7d06ea8eb3574432e77937229b656b724cbd098e8f532f1b1b7ba5ac1942052`
Native evidence: **available**

Independent source-semantics labels are single-agent review, not human annotation. Blinded and retrospective cases are reported separately.

## Certificate outcomes

| Split | Cases | Verified | Rejected | Unknown |
|---|---:|---:|---:|---:|
| development | 17 | 6 | 2 | 9 |
| holdout | 7 | 3 | 0 | 4 |

## Independent source-semantics evaluation

| Scope | Cases | Equivalent | Non-equivalent | False verified | False rejected | Missed verified | Decisive coverage | Decisive accuracy | End-to-end accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | 24 | 9 | 15 | 0 | 0 | 0 | 0.458 | 1.000 | 0.458 |
| blinded | 16 | 6 | 10 | 0 | 0 | 0 | 0.438 | 1.000 | 0.438 |

## Baselines and ablations

False verified means an arm accepts a case that the full automatic certificate does not verify. It is a relative safety diagnostic, not independent accuracy.

### development

| Arm | Verified | Unknown | Agreement | False verified | Missed verified |
|---|---:|---:|---:|---:|---:|
| `order_only_baseline` | 8 | 7 | 0.882 | 2 | 0 |
| `fp_trace_only_baseline` | 6 | 11 | 0.882 | 0 | 0 |
| `ablation_without_fp_trace` | 8 | 7 | 0.882 | 2 | 0 |
| `ablation_without_dependence_order` | 6 | 11 | 0.882 | 0 | 0 |
| `full_certificate` | 6 | 9 | 1.000 | 0 | 0 |

### holdout

| Arm | Verified | Unknown | Agreement | False verified | Missed verified |
|---|---:|---:|---:|---:|---:|
| `order_only_baseline` | 4 | 3 | 0.857 | 1 | 0 |
| `fp_trace_only_baseline` | 3 | 4 | 1.000 | 0 | 0 |
| `ablation_without_fp_trace` | 4 | 3 | 0.857 | 1 | 0 |
| `ablation_without_dependence_order` | 3 | 4 | 1.000 | 0 | 0 |
| `full_certificate` | 3 | 4 | 1.000 | 0 | 0 |

## Hold-out cases

| Case | Family | Certificate | SIMD evidence |
|---|---|---|---|
| `tsvc_vpvtv_vpvpv_safe` | `tsvc_vpvtv_vpvpv` | verified | unknown |
| `tsvc_vpvpv_vtv_safe` | `tsvc_vpvpv_vtv` | verified | unknown |
| `tsvc_vpvtv_vtv_safe` | `tsvc_vpvtv_vtv` | verified | unknown |
| `tsvc_vpvtv_vpvpv_alias` | `tsvc_vpvtv_vpvpv` | unknown | unknown |
| `tsvc_vpvtv_vpvpv_changed_expression` | `tsvc_vpvtv_vpvpv` | unknown | not_requested |
| `tsvc_vpvtv_vpvpv_changed_domain` | `tsvc_vpvtv_vpvpv` | unknown | not_requested |
| `tsvc_s1244_split` | `tsvc_s1244` | unknown | not_requested |

## Limitations

- Source labels are a single-agent semantics review, not human annotation.
- Sixteen blinded TSVC-derived cases are reported separately from eight retrospectively labeled synthetic cases.
- The 24-case adapted corpus does not support corpus-scale statistical claims.
- Correctness, emitted SIMD and measured speedup are separate evidence classes.
- Native SIMD rows remain unknown when the Clang/ELF toolchain is unavailable.
