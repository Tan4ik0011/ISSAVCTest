# ISAC rev3: единый числовой отчёт

Protocol commit: `6c3d73f76ea89e69a63f2c1a39e6343ce4a06abd`; baseline: `6998a9070fa4b59ea84dc076ee5d8be596c3c9d5`.
Все рисунки, таблицы и числовые утверждения DOCX rev3 должны читать `summary.json`.

## Correctness

| Corpus | Cases | Verified | Rejected | Unknown | Decisive | Replayed decisive | Coverage | Accuracy | False V/R |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
| adversarial | 28 | 6 | 5 | 17 | 11 | 10 | 0.393 | 1.0 | 0/0 |
| real | 24 | 9 | 2 | 13 | 11 | 0 | 0.458 | 1.0 | 0/0 |
| hpc | 7 | 0 | 0 | 7 | 0 | 0 | 0.000 | n/a | 0/0 |
| external NPB | 5 | 0 | 0 | 5 | 0 | 0 | 0.000 | n/a | 0/0 |

## Native executions

Adversarial: **784** ordinary + **100** alias = **884**; infrastructure errors **0**.

## s319 development example

Обе memory models имеют independently replayed `verified` и packed `vaddps`. Pointer adapter: emitted `gained` для `a` и `b`, scalar fallback сохранён. Aligned arrays: strict `gained` для `a` и `b`, scalar fallback отсутствует. Это development case, не transfer hold-out.

## Цена fail-closed на HPC

| Case | Ground truth | Rev2 | Rev3 | Причина |
|---|---|---|---|---|
| `minife_fused_waxpby_split_reversed` | non_equivalent | rejected | unknown | `recognized_fission_requires_general_fp_proof` |
| `hecbench_cross_kernel_output_fission` | non_equivalent | rejected | unknown | `fission_not_recognized` |
| `hecbench_cross2_kernel_output_fission` | non_equivalent | rejected | unknown | `fission_not_recognized` |
| `hecbench_cross3_kernel_output_fission` | non_equivalent | rejected | unknown | `fission_not_recognized` |
| `lulesh_calc_elem_node_normals_pfx_then_pfy_pfz` | equivalent | verified | unknown | `recognized_fission_requires_general_fp_proof` |
| `lulesh_calc_elem_node_normals_pfx_pfy_then_pfz` | equivalent | verified | unknown | `recognized_fission_requires_general_fp_proof` |
| `hecbench_resize_inner_index_fission` | non_equivalent | rejected | unknown | `fission_not_recognized` |

Потерянные решения не заменялись эвристиками после просмотра hold-out. Native differential остаётся отдельным bounded evidence и не повышает producer verdict.

## Speedup

Не измерялся.
