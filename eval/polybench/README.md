# ISSAVCT PolyBench planning portfolio

Этот набор фиксирует выбор 15 циклов и план преобразования. Кандидаты ещё не
генерировались и не измерялись.

| Case | Cohort | Decision | Strategy | Lowering ready |
|---|---|---|---|---|
| `stride_2mm_dot` | stride | planned | `trusted.avx2.constant_stride` | no |
| `stride_mvt_transposed` | stride | planned | `trusted.avx2.constant_stride` | no |
| `stride_covariance_dot` | stride | planned | `trusted.avx2.constant_stride` | no |
| `stride_heat3d_plane` | stride | planned | `trusted.avx2.constant_stride` | no |
| `stride_correlation_dot` | stride | planned | `trusted.avx2.constant_stride` | no |
| `alias_jacobi_region` | aliasing | planned | `trusted.avx2.elementwise.alias_guarded` | yes |
| `alias_mvt_region` | aliasing | planned | `trusted.avx2.elementwise.alias_guarded` | yes |
| `alias_deriche_combine` | aliasing | planned | `trusted.avx2.elementwise.alias_guarded` | yes |
| `reduction_gramschmidt_norm` | reduction | planned | `trusted.avx2.reduction_sum` | yes |
| `reduction_durbin` | reduction | planned | `trusted.avx2.reverse_reduction` | yes |
| `branching_correlation_region` | branching | requires_region_split | `—` | no |
| `branching_nussinov_split` | branching | policy_rejected | `—` | no |
| `recurrence_ludcmp` | recurrence | policy_rejected | `—` | no |
| `control_gemm_vectorized` | already_vectorized | baseline_only | `—` | no |
| `control_jacobi_vectorized` | already_vectorized | baseline_only | `—` | no |

`Lowering ready = no` не означает ошибку выбора. Блокеры сохранены в
`plan_readiness.blockers`; обычно это неполная геометрия многомерного доступа или
необходимость выделить transformation region.
