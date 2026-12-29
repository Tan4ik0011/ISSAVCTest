# Fission/FP expression certificate: experimental matrix

Protocol: `fission-expression-matrix-v1`
Corpus version: `expression-fission-corpus-v3`
Corpus SHA-256: `6ba86c57cb90417864375e43c72e6126d83374206a438d3c047ce5dba8278575`
Implementation SHA-256: `7a1b0bea9977c361922130bb77ac6c9c2182636b790f7f857160838303defda3`
Report SHA-256: `62193c28ea23a52a18a2365ad853859b9c44df9ebd29fd9d82198dc077cc50d5`
Native evidence: **available**

Independent source-semantics labels are single-agent review, not human annotation. Blinded and retrospective cases are reported separately.
## Commit-pinned upstream sources

| Case | Project | Function | Commit | License |
|---|---|---|---|---|
| `minife_fused_waxpby_split_reversed` | miniFE | `fused_waxpby` | `c79e0f7f7afdd6c8191936efce7a668316159cc3` | LGPL-2.1-or-later (upstream source notice) |
| `hecbench_cross_kernel_output_fission` | HeCBench | `cross_kernel` | `15fdcde284b70fa965eec1eb587a34e881267a8c` | BSD-3-Clause (HeCBench root LICENSE) |
| `hecbench_cross2_kernel_output_fission` | HeCBench | `cross2_kernel` | `15fdcde284b70fa965eec1eb587a34e881267a8c` | BSD-3-Clause (HeCBench root LICENSE) |
| `hecbench_cross3_kernel_output_fission` | HeCBench | `cross3_kernel` | `15fdcde284b70fa965eec1eb587a34e881267a8c` | BSD-3-Clause (HeCBench root LICENSE) |
| `lulesh_calc_elem_node_normals_pfx_then_pfy_pfz` | LULESH | `CalcElemNodeNormals` | `3e01c40b3281aadb7f996525cdd4a3354f6d3801` | BSD-3-Clause with additional LLNL/DOE notices in lulesh.cc |
| `lulesh_calc_elem_node_normals_pfx_pfy_then_pfz` | LULESH | `CalcElemNodeNormals` | `3e01c40b3281aadb7f996525cdd4a3354f6d3801` | BSD-3-Clause with additional LLNL/DOE notices in lulesh.cc |
| `hecbench_resize_inner_index_fission` | HeCBench | `resize` | `15fdcde284b70fa965eec1eb587a34e881267a8c` | Apache-2.0 (resize-omp directory LICENSE) |


## Certificate outcomes

| Split | Cases | Verified | Rejected | Unknown |
|---|---:|---:|---:|---:|
| development | 4 | 0 | 4 | 0 |
| holdout | 3 | 2 | 1 | 0 |

## Bounded source-schedule decisions

| Case | Decision | Proof or counterexample |
|---|---|---|
| `minife_fused_waxpby_split_reversed` | rejected | `unrestricted_same_cell_read_write_reordering` |
| `hecbench_cross_kernel_output_fission` | rejected | `unrestricted_same_cell_read_write_reordering` |
| `hecbench_cross2_kernel_output_fission` | rejected | `unrestricted_same_cell_read_write_reordering` |
| `hecbench_cross3_kernel_output_fission` | rejected | `unrestricted_same_cell_read_write_reordering` |
| `lulesh_calc_elem_node_normals_pfx_then_pfy_pfz` | verified | `zero_store_fission_preserves_final_state` |
| `lulesh_calc_elem_node_normals_pfx_pfy_then_pfz` | verified | `zero_store_fission_preserves_final_state` |
| `hecbench_resize_inner_index_fission` | rejected | `loop_carried_scalar_update_separated` |

## Independent source-semantics evaluation

| Scope | Cases | Equivalent | Non-equivalent | False verified | False rejected | Missed verified | Decisive coverage | Decisive accuracy | End-to-end accuracy |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| all | 7 | 2 | 5 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| blinded | 7 | 2 | 5 | 0 | 0 | 0 | 1.000 | 1.000 | 1.000 |

## Baselines and ablations

False verified means an arm accepts a case that the full automatic certificate does not verify. It is a relative safety diagnostic, not independent accuracy.

### development

| Arm | Verified | Unknown | Agreement | False verified | Missed verified |
|---|---:|---:|---:|---:|---:|
| `order_only_baseline` | 0 | 4 | 0.000 | 0 | 0 |
| `fp_trace_only_baseline` | 0 | 4 | 0.000 | 0 | 0 |
| `ablation_without_fp_trace` | 0 | 4 | 0.000 | 0 | 0 |
| `ablation_without_dependence_order` | 0 | 4 | 0.000 | 0 | 0 |
| `full_certificate` | 0 | 0 | 1.000 | 0 | 0 |

### holdout

| Arm | Verified | Unknown | Agreement | False verified | Missed verified |
|---|---:|---:|---:|---:|---:|
| `order_only_baseline` | 0 | 3 | 0.000 | 0 | 2 |
| `fp_trace_only_baseline` | 0 | 3 | 0.000 | 0 | 2 |
| `ablation_without_fp_trace` | 0 | 3 | 0.000 | 0 | 2 |
| `ablation_without_dependence_order` | 0 | 3 | 0.000 | 0 | 2 |
| `full_certificate` | 2 | 0 | 1.000 | 0 | 0 |

## Hold-out cases

| Case | Family | Certificate | SIMD evidence |
|---|---|---|---|
| `lulesh_calc_elem_node_normals_pfx_then_pfy_pfz` | `lulesh_calc_elem_node_normals_initialization` | verified | not_applicable |
| `lulesh_calc_elem_node_normals_pfx_pfy_then_pfz` | `lulesh_calc_elem_node_normals_initialization` | verified | not_applicable |
| `hecbench_resize_inner_index_fission` | `hecbench_resize_inner_indices` | rejected | not_applicable |

## Limitations

- Source labels are a single-agent semantics review, not human annotation.
- All seven upstream HPC cases have labels authored before the v3 runs.
- The seven-case corpus and three projects do not support corpus-scale statistical claims or broad HPC coverage claims.
- Correctness, emitted SIMD and measured speedup are separate evidence classes.
- Native SIMD rows remain unknown when the Clang/ELF toolchain is unavailable.
- Templates and upstream types use explicit shared compile shims/adapters; these are execution context, not modifications to the extracted originals.
- Decisive v3 rows use narrow zero-store, alias-reordering or loop-carried-scalar proofs; arbitrary FP fission still fails closed to unknown and no general C++ equivalence is claimed.
