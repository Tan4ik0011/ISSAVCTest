# Native fission/FP validation

Protocol: `fission-expression-native-validation-v1`
Matrix SHA-256: `4dc052cb91d21c12d4e0b40effb36ff0584ad445e8f84b6bb228b174b6354e08`
Report SHA-256: `32e5d6cb441b49359da06e64fb93d62089f76363b822633d20ea583e9dc19eff`
Compiler: `Debian clang version 14.0.6`
Objdump: `GNU objdump (GNU Binutils for Debian) 2.40`

Correctness uses equality of 64-bit checksums over exact six-array bit patterns through the common v3 adapter with `-ffp-contract=off`. SIMD evidence is compile-only. Timing and speedup are excluded.

## Differential correctness

| Case | Certificate | Differential | Boundary arguments |
|---|---|---|---:|
| `lulesh_calc_elem_node_normals_pfx_then_pfy_pfz` | unknown | verified | 14 |
| `lulesh_calc_elem_node_normals_pfx_pfy_then_pfz` | unknown | verified | 14 |
| `minife_fused_waxpby_split_reversed` | unknown | mismatch | 18 |
| `hecbench_cross_kernel_output_fission` | unknown | mismatch | 18 |
| `hecbench_cross2_kernel_output_fission` | unknown | mismatch | 18 |
| `hecbench_cross3_kernel_output_fission` | unknown | mismatch | 18 |
| `hecbench_resize_inner_index_fission` | unknown | mismatch | 14 |

Certificate-verified cases with a differential mismatch: **0**.

## Independent source-semantics evaluation

Labels are single-agent source review, not human annotation. Certificate and bounded differential outcomes are scored separately.

| Scope | Method | Cases | False verified | False rejected | Missed verified | Decisive coverage | Decisive accuracy | End-to-end accuracy |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| all | certificate | 7 | 0 | 0 | 2 | 0.000 | 0.000 | 0.000 |
| all | differential | 7 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| blinded | certificate | 7 | 0 | 0 | 2 | 0.000 | 0.000 | 0.000 |
| blinded | differential | 7 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 |

## SIMD evidence

Resolved vectorized fixed-bound expressions: **2**.
Confirmed SIMD-loss mutations: **2**.

| Evidence | Transition | Count |
|---|---|---:|
| fixed-bound mutation | generated | 2 |
| fixed-bound mutation | confirmed | 2 |
| fixed-bound mutation | partial | 0 |
| fixed-bound mutation | not_confirmed | 0 |
| fixed-bound mutation | unknown | 0 |

## Limitations

- Seven upstream pairs from three projects are a targeted case study, not a statistically representative HPC corpus.
- Source labels are single-agent semantics review, not human annotation.
- Certificate decisions are narrow source-schedule proofs or counterexamples, not a general C++ equivalence procedure.
- Differential testing covers bounded inputs and declared aliases, not a formal proof.
- Compile shims and adapters are explicit shared execution context; originals remain byte-exact upstream extractions.
- Mixed vector-body/scalar-epilogue provenance remains unknown by design.
- Timing and speedup are not collected; no performance claim is made.
