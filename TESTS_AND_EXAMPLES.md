# Актуальные тесты и примеры ISSAVCT

Полная проверка 09.10.2026: **1282 passed, 1 skipped** в Linux с GCC/Clang,
ASan/UBSan; дополнительно 29 проверок на Windows. Пропущен только opt-in live
LLM eval, реальные запросы Qwen не выполнялись. Подробности и исправления:
[work/all-tests-20261009/README.md](work/all-tests-20261009/README.md).

После очистки 9 октября 2026 web оставляет статический `/api/analyze` и ручной
`/api/benchmark`. Старые template/transform/portfolio маршруты удалены;
их API-тесты заменены `tests/test_workbench_scope.py`. Ниже также описаны
сохранённые контрольные и исторические эксперименты. План нового продукта:
[QWEN_CODE_GENERATION_PLAN.md](docs/QWEN_CODE_GENERATION_PLAN.md).

Основные источники истины — каталог `tests/`, корпус `eval/llm/manifest.json` и
примеры `examples/`.

## 1. Подготовка окружения

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements-dev.txt
python -m pytest --collect-only -q
python -m pytest -q
```

Интеграционные тесты требуют libclang 14, а нативные проверки кандидатов — GCC,
Clang, ASan и UBSan. На Windows полный контур удобнее запускать в Docker.

На 24 сентября 2026 года в текущем дереве обнаружено 592 тестовых случая до
остановки коллекции. Запуск системным Python 3.13 без dev-зависимостей остановился
на `ModuleNotFoundError: fastapi`; это ошибка окружения. Для воспроизводимого
результата используйте Python 3.11 и установите `requirements-dev.txt`.

## 2. Быстрые наборы

```bat
python -m pytest -q
python -m pytest -q -x
python -m pytest -q --maxfail=1
python -m pytest -q -k "not live_eval"
python -m pytest -q -m "not integration and not live_eval"
```

Маркеры из `pyproject.toml`:

- `integration` — требуется рабочий libclang;
- `live_eval` — требуется настроенный LLM endpoint и runner.

Live-тесты не входят в обязательный offline CI:

```bat
set RUN_LLM_LIVE_EVAL=1
python -m pytest tests\test_llm_live_eval.py -m live_eval -q
```

## 3. Карта тестов

| Область | Основные файлы |
|---|---|
| API, настройки и CLI | `test_api.py`, `test_main.py`, `test_compile_commands.py` |
| AST и выражения | `test_analyzer.py`, `test_ast_expression_ir.py`, `test_strategies.py` |
| DFG, aliasing и граф вызовов | `test_alias_guard.py`, `test_call_graph.py`, `test_transformation_region.py` |
| Rule/DSL и модели | `test_dsl_rules.py`, `test_models.py`, `test_optimizer.py` |
| Трансформации циклов | `test_transformer.py`, `test_transformer_p3.py`, `test_collapse_regression.py` |
| SIMD-план | `test_vectorization_ir.py`, `test_vector_plan_pipeline.py`, `test_vector_verification_matrix.py` |
| Trusted-генераторы | `test_llm_plan.py`, `test_row_major_generator.py`, `test_reverse_vectorization.py` |
| LLM и метрики | `test_llm_engine.py`, `test_llm_metrics.py`, `test_llm_live_eval.py` |
| Кандидаты и мутации | `test_candidate_verifier.py`, `test_candidate_mutations.py` |
| Runner и статистика | `test_benchmarker.py`, `test_benchmark_stats.py`, `test_queue.py` |
| Runtime verification | `test_runtime_verify.py`, `test_branch_verification.py` |
| PolyBench | `test_polybench_*.py` |
| Сквозной контур | `test_end_to_end.py` |

## 4. Профильные команды

```bat
python -m pytest tests\test_ast_expression_ir.py tests\test_strategies.py -q
python -m pytest tests\test_alias_guard.py tests\test_call_graph.py -q
python -m pytest tests\test_vectorization_ir.py tests\test_vector_plan_pipeline.py -q
python -m pytest tests\test_row_major_generator.py tests\test_reverse_vectorization.py -q
python -m pytest tests\test_candidate_verifier.py tests\test_benchmarker.py -q
python -m pytest tests\test_candidate_mutations.py -q
python -m pytest tests\test_runtime_verify.py tests\test_branch_verification.py -q
python -m pytest tests\test_api.py tests\test_end_to_end.py -q
```

## 5. Что обязана проверять матрица SIMD

Успешная компиляция не считается доказательством корректности. Матрица включает:

- нулевые и малые размеры;
- размеры `VF-1`, `VF`, `VF+1` и случаи со скалярным хвостом;
- выровненные и невыровненные адреса;
- непересекающиеся, полностью и частично пересекающиеся области;
- прямое и обратное частичное пересечение;
- специальные FP-значения, включая `-0`, бесконечности и NaN там, где допустимо;
- разные leading dimension и постоянные шаги;
- выполнение fast path и scalar fallback;
- сборку GCC и Clang;
- отдельные ASan и UBSan прогоны;
- поэлементное сравнение результата с заданной FP-политикой.

Статус `selected_accelerating` дополнительно требует минимум 15 парных измерений,
допустимый коэффициент вариации и нижнюю границу 95-процентного доверительного
интервала выше порога на обоих компиляторах.

## 6. Воспроизводимый eval

Mock-проверка без LLM и реального speedup:

```bat
docker compose run --rm cli llm-eval --provider mock --runs 3 --db /tmp/mock.db
```

Mock-speedup синтетический и не может использоваться как научный результат.

Trusted-генераторы и реальный runner:

```bat
docker compose exec -T web python -m Backend.main llm-eval --provider deterministic --runs 3 --db /spool/deterministic.db
docker compose exec -T web python -m Backend.main llm-report --db /spool/deterministic.db
```

Реальная модель:

```bat
docker compose exec -T web python -m Backend.main llm-eval --provider live --runs 3 --db /spool/live.db
docker compose exec -T web python -m Backend.main llm-report --db /spool/live.db
```

Выбор отдельных кейсов:

```bat
docker compose exec -T web python -m Backend.main llm-eval --provider deterministic --case simple_array --case branching --case aliasing --case reduction_avx2 --case recurrence --db /spool/demo.db
```

Кейс считается устойчиво выбранным, если `selected_accelerating` получен минимум в
двух из трёх независимых прогонов.

## 7. Мутационные проверки

```bat
docker compose exec -T web python eval/check_specialized_mutations.py
```

Набор намеренно удаляет scalar tail или alias fallback, портит индексы gather и
соответствие полей AoS, убирает доказательство layout и меняет арифметику.
Структурные дефекты должны отклоняться до исполнения, арифметические — на
runtime-сравнении.

## 8. Синтетические примеры

| Файл | Назначение |
|---|---|
| `e01_copy.cpp` | последовательное копирование |
| `e02_daxpy.cpp` | DAXPY/elementwise affine |
| `e03_sum_reduction.cpp` | суммирующая редукция |
| `e04_stencil_2d.cpp` | двумерный stencil |
| `e05_imperfect_nest.cpp` | несовершенное гнездо циклов |
| `e06_blend_branch.cpp` | простое ветвление и blend |
| `e07_jacobi_swap.cpp` | обмен буферов Jacobi |
| `e08_aos_particles.cpp` | Array of Structures |
| `e09_convolve.cpp` | свёртка |
| `e10_recurrence.cpp` | зависимость расстояния 1 |
| `e11_histogram.cpp` | косвенная запись |
| `e12_tiled_2d.cpp` | тайлинг 2D |
| `e13_convolve_fast.cpp` | оптимизированная свёртка |
| `e14_fill.cpp` | заполнение массива |
| `e15_dot_product.cpp` | скалярное произведение |
| `e16_max_reduction.cpp` | max reduction |
| `e17_min_ternary.cpp` | min через тернарное выражение |
| `e18_stencil_1d.cpp` | одномерный stencil |
| `e19_recurrence_dist2.cpp` | зависимость расстояния 2 |
| `e20_scatter.cpp` | косвенный scatter |
| `e21_assume_aligned.cpp` | доказанное выравнивание |
| `e22_misaligned_offset.cpp` | смещённый адрес |
| `e23_leading_dim.cpp` | leading dimension |
| `e24_non_unit_stride.cpp` | постоянный неединичный шаг |
| `e25_tile_footprint.cpp` | footprint тайла |
| `e26_outer_stride.cpp` | шаг внешнего блока |
| `e27_soa.cpp` | Structure of Arrays |
| `e28_3d_loop.cpp` | трёхмерное гнездо |
| `e29_float_type.cpp` | `float` и ширина SIMD |
| `e30_break_early.cpp` | ранний выход |
| `e31_func_call.cpp` | непрозрачный вызов функции |
| `e32_volatile.cpp` | volatile-доступ |
| `e33_while_loop.cpp` | неподдерживаемый while |
| `e34_nested_reduction.cpp` | вложенная редукция |
| `e35_existing_pragma.cpp` | уже существующая pragma |
| `e36_licm.cpp` | loop-invariant code motion |
| `e37_conditional_reduction.cpp` | условная редукция |
| `e38_complex_index.cpp` | сложный индекс |

Все эти файлы, PolyBench и `examples/real_tests` параметризованно проходят через
end-to-end AST-анализ в `test_ast_expression_ir.py`.

## 9. Минимальные демонстрации

### Безопасный elementwise-кандидат

```cpp
void scale(float* __restrict out, const float* __restrict in, int n) {
    for (int i = 0; i < n; ++i)
        out[i] = 2.0f * in[i] + 1.0f;
}
```

Ожидаются последовательные affine-доступы, отсутствие loop-carried зависимости,
SIMD-кандидат и scalar remainder.

### Runtime alias guard

```cpp
void add_one(double* a, double* b, int n) {
    for (int i = 0; i < n; ++i)
        a[i] = b[i] + 1.0;
}
```

Ожидаются полуинтервалы `a[0,n)` и `b[0,n)`, проверка пересечения, SIMD fast path
для разных областей и исходный скалярный путь при overlap.

### Masked branch

```cpp
void abs_values(float* out, const float* in, int n) {
    for (int i = 0; i < n; ++i) {
        if (in[i] > 0.0f)
            out[i] = in[i];
        else
            out[i] = -in[i];
    }
}
```

Ожидаются compare + blend, проверка обеих ветвей и scalar tail. Деление или побочный
эффект в ветви должны привести к безопасному отказу.

### Редукция

```cpp
double sum_values(const double* values, int n) {
    double sum = 0.0;
    for (int i = 0; i < n; ++i)
        sum += values[i];
    return sum;
}
```

Ожидаются отдельная FP-политика, несколько аккумуляторов, горизонтальное
суммирование и scalar remainder.

### Правильный безопасный отказ

```cpp
void recurrence(double* values, int n) {
    for (int i = 1; i < n; ++i)
        values[i] = values[i - 1] * 0.5 + values[i];
}
```

Ожидается `policy_rejected` из-за loop-carried зависимости. Отсутствие кандидата в
таком случае является корректным результатом.

## 10. PolyBench и реальные примеры

`examples/polybench/` содержит ядра линейной алгебры, stencil, datamining и medley.
Манифест `eval/polybench/manifest.json` фиксирует выбранные циклы и категории.

```bat
python eval\build_polybench_eval_manifest.py
python eval\generate_polybench_candidates.py
python eval\verify_polybench_candidates.py
python eval\polybench_vectorization_profile.py
```

`examples/real_tests/` содержит фрагменты FFmpeg, а
`examples/openblas_gemmkernel_4x4.c` — низкоуровневый пример.

## 11. Интерпретация результата

| Статус | Смысл |
|---|---|
| `selected_accelerating` | корректность и ускорение подтверждены GCC и Clang |
| `verified_no_gain` | корректно, но нет доказанного выигрыша |
| `compiler_specific_gain` | выигрыш только на одном компиляторе |
| `policy_rejected` | отрицательный safety-кейс корректно отклонён |
| `missing_proof` | генерация запрещена из-за неполного доказательства |
| `unsupported_pattern` | форма пока вне trusted-портфеля |
| `generator_pending` | положительный кейс размечен, генератора ещё нет |
| `verification_failed` | дефект кандидата или verifier-контракта |

Для научного отчёта сохраняйте версии CPU, ОС, Docker image, GCC, Clang, модели,
prompt/schema, режим provider-а, исходные времена и причины отказа. Не смешивайте
mock-speedup с реальными измерениями.
