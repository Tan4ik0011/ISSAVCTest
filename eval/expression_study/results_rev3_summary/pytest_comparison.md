# Сравнение полного pytest: baseline 6998a907 и rev3

Сравниваются фактические node ID из short test summary. `current_only` — это set difference, а не автоматически доказанная причинная регрессия. `baseline_only` не называется исправленным дефектом, поскольку набор тестов изменился.

| Run | Failed | Passed | Skipped | Warnings | Errors | Duration, s |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 94 | 3091 | 27 | 1 | 0 | 944.41 |
| current | 4 | 3232 | 27 | 1 | 0 | 1000.31 |

Полный pytest **не является зелёным**: current failures = 4.

Current-only `test_hpc_split_has_no_family_or_source_revision_leakage` падает с `KeyError: source_schedule`: тест безусловно обращается к полю, которого нет в части fail-closed сертификатов rev3. Семантический код после freeze не менялся; этот открытый дефект тестового ожидания не скрывается и не переименовывается в pass.

## Общие падения: 3

- `tests/test_search_workflow.py::test_actual_primary_controller_resumes_ui_pause_and_yields_after_one_visit`
- `tests/test_transformer.py::TestEngine::test_strip_mine_1d`
- `tests/test_tsvc_experiment_control.py::test_unstarted_control_reservations_are_released_after_completion`

## Только current (set difference): 1

- `tests/test_hpc_corpus.py::test_hpc_split_has_no_family_or_source_revision_leakage`

## Только baseline (set difference): 91

- `tests/test_checked_dataset.py::test_pinned_dataset_sources_and_template_contracts_match`
- `tests/test_checked_dataset.py::test_validator_rejects_program_split_leakage`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[equivalent-double]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[equivalent-float]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[flat-double]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[flat-float]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[local_bounds-double]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[local_bounds-float]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[local_dot-double]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[local_dot-float]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[rename-double]`
- `tests/test_gramschmidt_ast.py::test_development_supported_class[rename-float]`
- `tests/test_gramschmidt_ast.py::test_reject_unproved_semantics[A[i][j] = A[i][j] - Q[i][k] * R[k][j];-A[i][j] = A[i][j]`
- `tests/test_gramschmidt_ast.py::test_reject_unproved_semantics[DATA_TYPE nrm;-int nrm;-type]`
- `tests/test_gramschmidt_ast.py::test_reject_unproved_semantics[int i, j, k;-int i, j, k; int end=n;-bounds]`
- `tests/test_gramschmidt_ast.py::test_reject_unproved_semantics[nrm += A[i][k] * A[i][k];-nrm += A[i][k] * A[i][k]; puts("effect");-effects]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[A[i][j] = A[i][j] - Q[i][k] * R[k][j];-A[i][j] = A[i][j]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[Q[i][k] = A[i][k] / R[k][k];-Q[i][k] = A[i][k];]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[R[k][j] += Q[i][k] * A[i][j];-R[k][j] += Q[i][j] * A[i][j];]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[R[k][j] += Q[i][k] * A[i][j];-R[k][j] += Q[i][k] * A[i][j`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[R[k][j] = SCALAR_VAL(0.0);-R[k][j] = SCALAR_VAL(1.0);]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[int main(int argc, char** argv)-int main(int argc, char** argv) __attribute__((constructor))]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[k < _PB_N-k <= _PB_N]`
- `tests/test_gramschmidt_checked.py::test_changed_dependencies_or_extra_effects_are_rejected[nrm += A[i][k] * A[i][k];-nrm -= A[i][k] * A[i][k];]`
- `tests/test_gramschmidt_checked.py::test_macro_and_include_overrides_are_rejected[#define _PB_N (n+1)\n]`
- `tests/test_gramschmidt_checked.py::test_macro_and_include_overrides_are_rejected[#include "/etc/passwd"\n]`
- `tests/test_gramschmidt_checked.py::test_macro_and_include_overrides_are_rejected[#pragma GCC optimize("fast-math")\n]`
- `tests/test_gramschmidt_checked.py::test_original_full_translation_unit_is_recognized_without_adapter[double]`
- `tests/test_gramschmidt_checked.py::test_original_full_translation_unit_is_recognized_without_adapter[float]`
- `tests/test_gramschmidt_checked.py::test_plans_cannot_contain_code_or_boolean_offsets`
- `tests/test_gramschmidt_checked.py::test_rule_accepts_comments_and_formatting_but_keeps_byte_identity`
- `tests/test_polybench_matrix_candidates.py::test_distributes_initializers_and_keeps_ordered_arithmetic[2mm-2]`
- `tests/test_polybench_matrix_candidates.py::test_distributes_initializers_and_keeps_ordered_arithmetic[3mm-3]`
- `tests/test_polybench_matrix_candidates.py::test_other_loop_shapes_are_explicitly_unsupported[gemm]`
- `tests/test_polybench_matrix_candidates.py::test_other_loop_shapes_are_explicitly_unsupported[mvt]`
- `tests/test_polybench_matrix_candidates.py::test_other_loop_shapes_are_explicitly_unsupported[seidel-2d]`
- `tests/test_polybench_matrix_candidates.py::test_other_loop_shapes_are_explicitly_unsupported[syrk]`
- `tests/test_polybench_matrix_candidates.py::test_other_loop_shapes_are_explicitly_unsupported[trmm]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[A[i][k]-tmp[i][k]]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[SCALAR_VAL(0.0)-B[k][j]]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[_PB_NK;-j;]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[alpha * A[i][k]-f(A[i][k])]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[k < _PB_NK-k <= _PB_NK]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[k = 0-k = j]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains[tmp[i][j] +=-tmp[i][j+1] +=]`
- `tests/test_polybench_matrix_candidates.py::test_rejects_unknown_base_and_changed_allocation_call_context`
- `tests/test_polybench_qwen_v3.py::test_compiler_facts_precede_model_and_generator_requires_explicit_request`
- `tests/test_polybench_repair_context.py::test_real_polybench_request_is_smaller_without_losing_previous_replacement`
- `tests/test_polybench_tools_v3.py::test_generator_reads_current_source_and_does_not_load_old_candidates`
- `tests/test_projection_region.py::test_address_of_submatrix_is_a_proven_view_and_bad_initialization_refuses`
- `tests/test_projection_region.py::test_identity_covers_ir_source_and_context_and_no_plan_code`
- `tests/test_projection_region.py::test_strided_vector_and_equivalent_indices_use_same_abstract_operations`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[audit[0]=total;-if(columns>0) audit[0]=total;]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[audit[0]=total;-return; audit[0]=total;]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[audit[0]=total;-unknown(total); audit[0]=total;]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[coefficient+=matrix[sample*pitch+column]*direction[sample];-coefficient+=matrix[sample*pitch+column+1]*direction[sample];]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[coefficients[column]=coefficient;-coefficients[column]=coefficient; rows--;]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[matrix[sample*pitch+column]-=direction[sample]*coefficient;-matrix[sample*pitch+column]-=direction[sample]*total;]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[total+=coefficient;-if(columns) return; total+=coefficient;]`
- `tests/test_projection_region.py::test_unknown_effects_dependencies_and_exits_refuse[total+=coefficient;-total+=matrix[column];]`
- `tests/test_projection_region.py::test_whole_context_is_kept_and_ir_has_no_clang_nodes[#include "gramschmidt.h"\nvoid project(DATA_TYPE *matrix,const DATA_TYPE *direction,DATA_TYPE *coefficients,\n             DATA_TYPE *audit,int rows,int columns,int pitch,int first,\n             int row_origin,int column_origin,int vector_origin,DATA_TYPE marker){\n const int stop_rows=rows,stop_columns=columns;\n DATA_TYPE total=marker,coefficient=marker;\n DATA_TYPE *sub=matrix+row_origin*pitch+column_origin;\n const DATA_TYPE *shared=direction+vector_origin;\n DATA_TYPE *output=coefficients+column_origin;\n audit[2]=marker*marker;\n for(int t=0;t<columns;++t) output[t]+=marker;\n\n for(int column=first;column<stop_columns;++column){\n  coefficient=0;\n  for(int sample=0;sample<stop_rows;++sample)\n   coefficient+=sub[sample*pitch+column]*shared[sample];\n  output[column]=coefficient;\n  for(int sample=0;sample<stop_rows;++sample)\n   sub[sample*pitch+column]-=shared[sample]*coefficient;\n  total+=coefficient;\n }\n audit[0]=total;\n audit[1]=coefficient;\n for(int t=0;t<columns;++t) audit[3+t]=output[t]+marker;\n\n}\n-double]`
- `tests/test_projection_region.py::test_whole_context_is_kept_and_ir_has_no_clang_nodes[#include "gramschmidt.h"\nvoid project(DATA_TYPE *matrix,const DATA_TYPE *direction,DATA_TYPE *coefficients,\n             DATA_TYPE *audit,int rows,int columns,int pitch,int first,\n             int row_origin,int column_origin,int vector_origin,DATA_TYPE marker){\n const int stop_rows=rows,stop_columns=columns;\n DATA_TYPE total=marker,coefficient=marker;\n DATA_TYPE *sub=matrix+row_origin*pitch+column_origin;\n const DATA_TYPE *shared=direction+vector_origin;\n DATA_TYPE *output=coefficients+column_origin;\n audit[2]=marker*marker;\n for(int t=0;t<columns;++t) output[t]+=marker;\n\n for(int column=first;column<stop_columns;++column){\n  coefficient=0;\n  for(int sample=0;sample<stop_rows;++sample)\n   coefficient+=sub[sample*pitch+column]*shared[sample];\n  output[column]=coefficient;\n  for(int sample=0;sample<stop_rows;++sample)\n   sub[sample*pitch+column]-=shared[sample]*coefficient;\n  total+=coefficient;\n }\n audit[0]=total;\n audit[1]=coefficient;\n for(int t=0;t<columns;++t) audit[3+t]=output[t]+marker;\n\n}\n-float]`
- `tests/test_projection_region.py::test_whole_context_is_kept_and_ir_has_no_clang_nodes[#include "gramschmidt.h"\nvoid project(DATA_TYPE *matrix,const DATA_TYPE *direction,DATA_TYPE *coefficients,\n             DATA_TYPE *audit,int rows,int columns,int pitch,int first,\n             int row_origin,int column_origin,int vector_origin,DATA_TYPE marker){\n const int stop_rows=rows,stop_columns=columns;\n DATA_TYPE total=marker,coefficient=marker;\n for(int column=first;column<stop_columns;++column){\n  coefficient=0;\n  for(int sample=0;sample<stop_rows;++sample)\n   coefficient+=matrix[sample*pitch+column]*direction[sample];\n  coefficients[column]=coefficient;\n  for(int sample=0;sample<stop_rows;++sample)\n   matrix[sample*pitch+column]-=direction[sample]*coefficient;\n  total+=coefficient;\n }\n audit[0]=total;\n audit[1]=coefficient;\n}\n-double]`
- `tests/test_projection_region.py::test_whole_context_is_kept_and_ir_has_no_clang_nodes[#include "gramschmidt.h"\nvoid project(DATA_TYPE *matrix,const DATA_TYPE *direction,DATA_TYPE *coefficients,\n             DATA_TYPE *audit,int rows,int columns,int pitch,int first,\n             int row_origin,int column_origin,int vector_origin,DATA_TYPE marker){\n const int stop_rows=rows,stop_columns=columns;\n DATA_TYPE total=marker,coefficient=marker;\n for(int column=first;column<stop_columns;++column){\n  coefficient=0;\n  for(int sample=0;sample<stop_rows;++sample)\n   coefficient+=matrix[sample*pitch+column]*direction[sample];\n  coefficients[column]=coefficient;\n  for(int sample=0;sample<stop_rows;++sample)\n   matrix[sample*pitch+column]-=direction[sample]*coefficient;\n  total+=coefficient;\n }\n audit[0]=total;\n audit[1]=coefficient;\n}\n-float]`
- `tests/test_real_row_study.py::test_frozen_corpus_separates_originals_and_adapters_and_keeps_provenance`
- `tests/test_typed_projection.py::test_gramschmidt_norm_may_not_have_persistent_storage`
- `tests/test_typed_projection.py::test_grouping_casts_and_intermediate_values_are_not_flattened`
- `tests/test_typed_projection.py::test_induction_values_are_not_misclassified_as_invariant_scalars[  dot=seed;-  dot=seed+(DATA_TYPE)j;-double]`
- `tests/test_typed_projection.py::test_induction_values_are_not_misclassified_as_invariant_scalars[  dot=seed;-  dot=seed+(DATA_TYPE)j;-float]`
- `tests/test_typed_projection.py::test_induction_values_are_not_misclassified_as_invariant_scalars[((double)dot*tau)-((double)dot*(tau+(double)j))-double]`
- `tests/test_typed_projection.py::test_induction_values_are_not_misclassified_as_invariant_scalars[((double)dot*tau)-((double)dot*(tau+(double)j))-float]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  c[j]=scaled;-  c[j]=scaled*tau;-coefficient_store]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  c[j]=scaled;-  c[j]=scaled; break;-control_exit]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  c[j]=scaled;-  if(rows)c[j]=scaled;-conditional_region]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  dot=seed;-  dot=dot;-loop_carried_scalar]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  scaled=(DATA_TYPE)((double)dot*tau);-  scaled=(DATA_TYPE)((double)dot*dot);-scale_shape]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  scaled=(DATA_TYPE)((double)dot*tau);-  scaled=(DATA_TYPE)((double)dot+tau);-scale_shape]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  scaled=(DATA_TYPE)((double)dot*tau);-  scaled=(DATA_TYPE)(tau/(double)dot);-scale_shape]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  scaled=(DATA_TYPE)((double)dot*tau);--phase_order]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[  scaled=(DATA_TYPE)((double)dot*tau);\n  c[j]=scaled;-  c[j]=dot;\n  scaled=(DATA_TYPE)((double)dot*tau);-scale_effect]`
- `tests/test_typed_projection.py::test_other_schedules_and_dependencies_refuse[v[i]*c[j]-v[i]*dot-update_coefficient]`
- `tests/test_typed_projection.py::test_plan_identity_includes_types_operations_grouping_and_store_schedule`
- `tests/test_typed_projection.py::test_storage_lifetime_is_part_of_independence_not_a_token_variation`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[double-#include "gramschmidt.h"\nvoid project(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n DATA_TYPE dot=seed, scaled=seed;\n for(int j=first;j<columns;++j){\n  dot=seed;\n  for(int i=0;i<rows;++i)dot+=a[i*pitch+j]*v[i];\n  scaled=(DATA_TYPE)((double)dot*tau);\n  c[j]=dot;\n  for(int i=0;i<rows;++i)a[i*pitch+j]-=v[i]*scaled;\n }\n audit[0]=dot;audit[1]=scaled;audit[2]=c[0];audit[3]=a[0];\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[double-#include "gramschmidt.h"\nvoid project(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n DATA_TYPE dot=seed, scaled=seed;\n for(int j=first;j<columns;++j){\n  dot=seed;\n  for(int i=0;i<rows;++i)dot+=a[i*pitch+j]*v[i];\n  scaled=(DATA_TYPE)((double)dot*tau);\n  c[j]=scaled;\n  for(int i=0;i<rows;++i)a[i*pitch+j]-=v[i]*c[j];\n }\n audit[0]=dot;audit[1]=scaled;audit[2]=c[0];audit[3]=a[0];\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[double-#include "gramschmidt.h"\nvoid weighted_projection(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n double dot=(double)seed,scaled=(double)seed;\n DATA_TYPE rounded=seed;\n for(int col=first;col<columns;++col){\n  dot=(double)seed;\n  for(int row=0;row<rows;++row)dot=dot+((double)a[row*pitch+col]*(double)v[row]);\n  scaled=(dot*tau)*0.5;\n  rounded=(DATA_TYPE)scaled;\n  c[col]=rounded;\n  for(int row=0;row<rows;++row)a[row*pitch+col]=(DATA_TYPE)((double)a[row*pitch+col]-((double)v[row]*scaled));\n }\n audit[0]=(DATA_TYPE)dot;audit[1]=(DATA_TYPE)scaled;audit[2]=rounded;\n audit[3]=(DATA_TYPE)(scaled-(double)rounded);\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[double-#include "gramschmidt.h"\nvoid weighted_projection(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n double dot=(double)seed,scaled=(double)seed;\n DATA_TYPE rounded=seed;\n for(int col=first;col<columns;++col){\n  double inner=(double)seed;\n  for(int row=0;row<rows;++row)inner=inner+((double)a[row*pitch+col]*(double)v[row]);\n  scaled=(inner*tau)*0.5;\n  rounded=(DATA_TYPE)scaled;\n  c[col]=rounded;\n  for(int row=0;row<rows;++row)a[row*pitch+col]=(DATA_TYPE)((double)a[row*pitch+col]-((double)v[row]*scaled));\n }\n audit[0]=(DATA_TYPE)dot;audit[1]=(DATA_TYPE)scaled;audit[2]=rounded;\n audit[3]=(DATA_TYPE)(scaled-(double)rounded);\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[float-#include "gramschmidt.h"\nvoid project(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n DATA_TYPE dot=seed, scaled=seed;\n for(int j=first;j<columns;++j){\n  dot=seed;\n  for(int i=0;i<rows;++i)dot+=a[i*pitch+j]*v[i];\n  scaled=(DATA_TYPE)((double)dot*tau);\n  c[j]=dot;\n  for(int i=0;i<rows;++i)a[i*pitch+j]-=v[i]*scaled;\n }\n audit[0]=dot;audit[1]=scaled;audit[2]=c[0];audit[3]=a[0];\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[float-#include "gramschmidt.h"\nvoid project(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n DATA_TYPE dot=seed, scaled=seed;\n for(int j=first;j<columns;++j){\n  dot=seed;\n  for(int i=0;i<rows;++i)dot+=a[i*pitch+j]*v[i];\n  scaled=(DATA_TYPE)((double)dot*tau);\n  c[j]=scaled;\n  for(int i=0;i<rows;++i)a[i*pitch+j]-=v[i]*c[j];\n }\n audit[0]=dot;audit[1]=scaled;audit[2]=c[0];audit[3]=a[0];\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[float-#include "gramschmidt.h"\nvoid weighted_projection(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n double dot=(double)seed,scaled=(double)seed;\n DATA_TYPE rounded=seed;\n for(int col=first;col<columns;++col){\n  dot=(double)seed;\n  for(int row=0;row<rows;++row)dot=dot+((double)a[row*pitch+col]*(double)v[row]);\n  scaled=(dot*tau)*0.5;\n  rounded=(DATA_TYPE)scaled;\n  c[col]=rounded;\n  for(int row=0;row<rows;++row)a[row*pitch+col]=(DATA_TYPE)((double)a[row*pitch+col]-((double)v[row]*scaled));\n }\n audit[0]=(DATA_TYPE)dot;audit[1]=(DATA_TYPE)scaled;audit[2]=rounded;\n audit[3]=(DATA_TYPE)(scaled-(double)rounded);\n}\n]`
- `tests/test_typed_projection.py::test_typed_sequence_and_separate_coefficient_store[float-#include "gramschmidt.h"\nvoid weighted_projection(DATA_TYPE *a,const DATA_TYPE *v,DATA_TYPE *c,DATA_TYPE *audit,\n int rows,int columns,int pitch,int first,DATA_TYPE seed,double tau){\n double dot=(double)seed,scaled=(double)seed;\n DATA_TYPE rounded=seed;\n for(int col=first;col<columns;++col){\n  double inner=(double)seed;\n  for(int row=0;row<rows;++row)inner=inner+((double)a[row*pitch+col]*(double)v[row]);\n  scaled=(inner*tau)*0.5;\n  rounded=(DATA_TYPE)scaled;\n  c[col]=rounded;\n  for(int row=0;row<rows;++row)a[row*pitch+col]=(DATA_TYPE)((double)a[row*pitch+col]-((double)v[row]*scaled));\n }\n audit[0]=(DATA_TYPE)dot;audit[1]=(DATA_TYPE)scaled;audit[2]=rounded;\n audit[3]=(DATA_TYPE)(scaled-(double)rounded);\n}\n]`

## Итоговая строка current

`4 failed, 3232 passed, 27 skipped, 1 warning in 1000.31s (0:16:40)`
