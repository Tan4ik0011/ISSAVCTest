# Fission/FP expression certificate: experimental matrix

Protocol: `fission-expression-matrix-v1`
Corpus version: `expression-fission-corpus-v4`
Corpus SHA-256: `65eb02334d17e8992f8535b0a43a40553ec18462adb758fa304cb77af8f84592`
Implementation SHA-256: `4f2e304a496f6b5ac41955c6131715dd1578e83beca985adddf9c897617c7e85`
Report SHA-256: `57e62ae096a7aa030bee1b217ed3ee1e3891ff108ec204697dc2f475a66483f2`
Native evidence: **disabled**

Construction-time labels are independent of ISAC outputs. Whole families were assigned before certificates; variants are clustered by family.

## Certificate outcomes

| Split | Cases | Verified | Rejected | Unknown |
|---|---:|---:|---:|---:|
| development | 56 | 24 | 8 | 24 |
| holdout | 32 | 8 | 8 | 16 |

## Independent source-semantics evaluation

| Scope | Cases | Equivalent | Non-equivalent | False verified | False rejected | Missed verified | Decisive coverage | Decisive accuracy | End-to-end accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | 88 | 56 | 32 | 0 | 0 | 24 | 0.545 | 1.000 | 0.545 |
| blinded | 88 | 56 | 32 | 0 | 0 | 24 | 0.545 | 1.000 | 0.545 |

## Baselines and ablations

For corpus v4 all arms are evaluated against construction-time ground truth; no arm is evaluated against the full certificate.

### development

| Arm | Verified | Rejected | Unknown | False verified | Coverage | Accuracy | Wilson 95 % |
|---|---:|---:|---:|---:|---:|---:|---|
| `syntax_only_baseline` | 48 | 0 | 8 | 8 | 0.857 | 0.714 | [0.585; 0.816] |
| `ablation_without_zero_store_rule` | 0 | 8 | 48 | 0 | 0.143 | 0.143 | [0.074; 0.257] |
| `ablation_without_alias_counterexample` | 24 | 8 | 24 | 0 | 0.571 | 0.571 | [0.441; 0.692] |
| `ablation_without_scalar_recurrence_rule` | 24 | 0 | 32 | 0 | 0.429 | 0.429 | [0.308; 0.559] |
| `ablation_without_expression_identity` | 24 | 8 | 24 | 0 | 0.571 | 0.571 | [0.441; 0.692] |
| `independent_bounded_replay` | 24 | 8 | 24 | 0 | 0.571 | 0.571 | [0.441; 0.692] |
| `full_certificate` | 24 | 8 | 24 | 0 | 0.571 | 0.571 | [0.441; 0.692] |

### holdout

| Arm | Verified | Rejected | Unknown | False verified | Coverage | Accuracy | Wilson 95 % |
|---|---:|---:|---:|---:|---:|---:|---|
| `syntax_only_baseline` | 24 | 0 | 8 | 8 | 0.750 | 0.500 | [0.336; 0.664] |
| `ablation_without_zero_store_rule` | 8 | 8 | 16 | 0 | 0.500 | 0.500 | [0.336; 0.664] |
| `ablation_without_alias_counterexample` | 8 | 0 | 24 | 0 | 0.250 | 0.250 | [0.133; 0.421] |
| `ablation_without_scalar_recurrence_rule` | 8 | 8 | 16 | 0 | 0.500 | 0.500 | [0.336; 0.664] |
| `ablation_without_expression_identity` | 8 | 8 | 16 | 0 | 0.500 | 0.500 | [0.336; 0.664] |
| `independent_bounded_replay` | 0 | 8 | 24 | 0 | 0.250 | 0.250 | [0.133; 0.421] |
| `full_certificate` | 8 | 8 | 16 | 0 | 0.500 | 0.500 | [0.336; 0.664] |

## Hold-out cases

| Case | Family | Certificate | SIMD evidence |
|---|---|---|---|
| `restrict_pointwise_split_00` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_00` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_00` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_00` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_01` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_01` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_01` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_01` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_02` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_02` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_02` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_02` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_03` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_03` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_03` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_03` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_04` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_04` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_04` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_04` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_05` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_05` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_05` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_05` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_06` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_06` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_06` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_06` | `changed_domain` | unknown | not_requested |
| `restrict_pointwise_split_07` | `restrict_pointwise_split` | verified | not_requested |
| `alias_reordered_07` | `alias_reordered` | rejected | not_applicable |
| `volatile_unknown_control_07` | `volatile_unknown_control` | unknown | not_requested |
| `changed_domain_07` | `changed_domain` | unknown | not_requested |

## Limitations

- Construction labels are independent of ISAC outputs but are not human annotation.
- Eight variants per family are clustered; family bootstrap is reported alongside naive Wilson intervals.
- Volatile/domain/expression controls deliberately measure fail-closed coverage as well as safety.
- Independent semantic replay covers three bounded rules; generic FP certificates are not counted as independently replayed.
- This synthetic construction corpus is reported separately from the seven upstream HPC pairs.
- Correctness, emitted SIMD and measured speedup are separate evidence classes; speedup is not measured.
