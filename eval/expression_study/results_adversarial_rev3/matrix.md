# Fission/FP expression certificate: experimental matrix

Protocol: `fission-expression-matrix-v1`
Corpus version: `expression-fission-corpus-v5`
Corpus SHA-256: `336b3a6e78fa8523ba00fde60a677f15385e13e61e2436abd766d8603abc0e0e`
Implementation SHA-256: `346ff4510ccdb33cc141019acfc7d4c5c5f2681c0231b0f6650e5fc27cefd7f0`
Report SHA-256: `a45f5d718040cf10ac5b14afa1c559c7342b58b972b32496e3a78d15dd4e5b3d`
Native evidence: **available**

Construction-time labels are independent of ISAC outputs. Whole families were assigned before certificates; variants are clustered by family.

## Decision accounting

Unique pairs: **28**; decisive: **11**; independently replayed decisive: **10**; false verified/rejected: **0/0**; missed verified: **11**.

The family-cluster interval uses central 2.5%/97.5% percentiles with linear interpolation over 2000 deterministic resamples.

## Certificate outcomes

| Split | Cases | Verified | Rejected | Unknown |
|---|---:|---:|---:|---:|
| development | 21 | 4 | 4 | 13 |
| holdout | 7 | 2 | 1 | 4 |

## Independent source-semantics evaluation

| Scope | Cases | Equivalent | Non-equivalent | False verified | False rejected | Missed verified | Decisive coverage | Decisive accuracy | End-to-end accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | 28 | 17 | 11 | 0 | 0 | 11 | 0.393 | 1.000 | 0.393 |
| blinded | 28 | 17 | 11 | 0 | 0 | 11 | 0.393 | 1.000 | 0.393 |

## Baselines and ablations

For corpus v4 all arms are evaluated against construction-time ground truth; no arm is evaluated against the full certificate.

### development

| Arm | Verified | Rejected | Unknown | False verified | Coverage | Accuracy | Wilson 95 % |
|---|---:|---:|---:|---:|---:|---:|---|
| `syntax_only_baseline` | 20 | 0 | 1 | 7 | 0.952 | 0.619 | [0.409; 0.792] |
| `ablation_without_zero_store_rule` | 1 | 4 | 16 | 0 | 0.238 | 0.238 | [0.106; 0.451] |
| `ablation_without_alias_counterexample` | 4 | 2 | 15 | 0 | 0.286 | 0.286 | [0.138; 0.500] |
| `ablation_without_scalar_recurrence_rule` | 4 | 2 | 15 | 0 | 0.286 | 0.286 | [0.138; 0.500] |
| `ablation_without_expression_identity_evidence` | 3 | 4 | 14 | 0 | 0.333 | 0.333 | [0.172; 0.546] |
| `independent_bounded_replay` | 3 | 4 | 14 | 0 | 0.333 | 0.333 | [0.172; 0.546] |
| `full_certificate` | 4 | 4 | 13 | 0 | 0.381 | 0.381 | [0.208; 0.591] |

### holdout

| Arm | Verified | Rejected | Unknown | False verified | Coverage | Accuracy | Wilson 95 % |
|---|---:|---:|---:|---:|---:|---:|---|
| `syntax_only_baseline` | 6 | 0 | 1 | 2 | 0.857 | 0.571 | [0.250; 0.842] |
| `ablation_without_zero_store_rule` | 0 | 1 | 6 | 0 | 0.143 | 0.143 | [0.026; 0.513] |
| `ablation_without_alias_counterexample` | 2 | 1 | 4 | 0 | 0.429 | 0.429 | [0.158; 0.750] |
| `ablation_without_scalar_recurrence_rule` | 2 | 0 | 5 | 0 | 0.286 | 0.286 | [0.082; 0.641] |
| `ablation_without_expression_identity_evidence` | 2 | 1 | 4 | 0 | 0.429 | 0.429 | [0.158; 0.750] |
| `independent_bounded_replay` | 2 | 1 | 4 | 0 | 0.429 | 0.429 | [0.158; 0.750] |
| `full_certificate` | 2 | 1 | 4 | 0 | 0.429 | 0.429 | [0.158; 0.750] |

## Hold-out cases

| Case | Family | Certificate | SIMD evidence |
|---|---|---|---|
| `zero_simple` | `zero_simple` | verified | not_applicable |
| `zero_affine` | `zero_affine` | verified | not_applicable |
| `identity_mul_one` | `identity_mul_one` | unknown | unknown |
| `identity_div_one` | `identity_div_one` | unknown | unknown |
| `scalar_divide` | `scalar_divide` | rejected | not_applicable |
| `scalar_complex_delta` | `scalar_complex_delta` | unknown | unknown |
| `changed_expression` | `changed_expression` | unknown | unknown |

## Limitations

- Construction labels are independent of ISAC outputs but are not human annotation.
- Family clusters are reported alongside naive Wilson intervals; corpus v5 contains exactly one unique byte pair per family.
- Volatile/domain/expression controls deliberately measure fail-closed coverage as well as safety.
- Independent semantic replay covers four bounded rules; generic FP certificates are not counted as independently replayed.
- This synthetic construction corpus is reported separately from upstream HPC pairs; v5 is adversarial validation, not unseen external evidence.
- Correctness, emitted SIMD and measured speedup are separate evidence classes; speedup is not measured.
