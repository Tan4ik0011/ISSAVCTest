# ISAC rev4: freeze исправления границы и протокола переноса

Дата фиксации: 2026-12-28. Базовая ревизия: `4d5f2ea7bf746a28b6770ecaa1a9d0b8c98cf293`.

Документ и перечисленные implementation/runner hashes фиксируются **до скачивания и просмотра функций новых проектов**. Rev3 и `results_*_rev3` являются неизменяемой базой сравнения. После freeze нельзя менять semantic-правила, seed, критерии отбора, ranking или состав выбранной выборки по результатам certifier/native/SIMD. Для каждой выбранной пары transformation, допустимые входы, expected label/rationale и native adapter фиксируются в `corpus.json` до первого вызова certifier. Если после просмотра выборки потребуется другое правило, первоначальный результат сохраняется, а новая оценка требует свежей выборки.

## 1. Исправление фактической границы цикла

- Producer и independent verifier вычисляют object-like macro в точной исходной позиции исследуемого цикла и в позиции **каждого** прохода кандидата.
- Учитываются активные `#define`, `#undef`, `#if/#ifdef/#ifndef/#elif/#else/#endif`, quoted headers и command-line definitions. Неактивные ветки не меняют macro environment.
- Положительное bounded-решение требует одинаковый reliable replacement-list и один десятичный integer literal во всех проходах. Data-dependent, отсутствующая, различающаяся или недоступная без build context граница даёт `unknown` с конкретной причиной.
- Producer (`macro_context.py`) и verifier (`macro_replay.py`) имеют отдельные реализации preprocessor replay; verifier не импортирует producer или его macro evaluator и не доверяет значению из сертификата.
- Directive-only gap между проходами не меняет остальную fission-грамматику. Изменение границы только перед вторым проходом обнаруживается отдельно.
- `effective_loop_bound_literal_proven` — диагностика успешно установленной границы; `effective_loop_bound_not_proven` и `effective_loop_bound_context_unavailable` не допускают decisive verdict по этому правилу.

### Постоянные регрессии

| Случай | До rev4 | После freeze |
|---|---|---|
| Неизменённый `s319`, `LEN_1D=32000` | verified / replayed verified | verified / replayed verified |
| Одинаковая data-dependent граница | не засчитывается как доказанная | unknown / unknown |
| `#define 32000 → #undef → #define (32000 * (a[0] == 0))` | verified / replayed verified | unknown / unknown |
| Только candidate `32000 → 31999` | verified у producer | unknown / fail-closed |
| Изменение только перед вторым проходом | не покрывалось | unknown / unknown |
| Другое значение в `#if 0` | не покрывалось | verified / replayed verified |
| Header/CLI context | не проверялся independent replay | verified при том же context; unknown при missing/wrong context |
| Forged positive certificate | подтверждался для macro-контрпримера | integrity/semantic disagreement, unknown |

Pre-fix исходники, driver, вход и фактические результаты находятся в `eval/expression_study/results_rev4_pre_fix`. На пяти попарно непересекающихся нулевых массивах, кроме `c[0]=1`, Clang и GCC вернули original `2`, candidate `0`. Post-fix native/SIMD evidence находится в `results_upstream_simd_rev4`; `s319` обозначен как development case, использованный при разработке правила, а не transfer hold-out.

Перед freeze: `66 passed, 1 skipped` в targeted semantic/certificate gate. Skip — Windows native Clang smoke; фактический Linux native runner выполнен отдельно с нулём infrastructure errors. Ruff изменённых файлов с единственным исключением существующего `N999` и `git diff --check` обязаны пройти до freeze.

## 2. Два новых проекта и отбор

| Проект | Repository | Зафиксированный HEAD commit |
|---|---|---|
| miniAero | `https://github.com/Mantevo/miniAero` | `66f204e8074703c6f791785dfede05368c0b943f` |
| miniAMR | `https://github.com/Mantevo/miniAMR` | `635fef2f83558f09805725428daf366c32428d0c` |

До freeze имена `miniAero` и `miniAMR` отсутствуют в tracked tree и корпусных manifests текущего ISAC. `miniMD` отклонён, поскольку уже использован в `eval/hpc_corpus/fetch_sources.py`. TSVC, NPB, LULESH, miniFE, HeCBench и старые snapshots не участвуют в новой выборке. Commit SHA получены через `git ls-remote ... HEAD`; содержимое функций до freeze не скачивалось и не просматривалось.

Selection runner: `eval/expression_study/select_rev4_holdout.py`, protocol ID `isac-rev4-miniAero-miniAMR-selection-v1`. После freeze pinned snapshots помещаются в `eval/hpc_corpus/sources_rev4/<project>/<commit>`; runner публикует полный eligible inventory, всю выбранную выборку и shortfall в `selection.json`.

Единица отбора — уникальные полные байты одного standalone C/C++ `for`-цикла. Байтовые дубли объединяются до ranking. Сканируются `.c/.cc/.cpp/.cxx` в pinned snapshot, кроме path components `test/tests/testing/example/examples/driver/drivers`.

Критерии включения:

1. Цикл безусловно стоит непосредственно в function-body scope.
2. Header имеет вид `for (integer i = 0; i < BOUND; ++i)` с одним local IV; bound — identifier или decimal integer; допускаются эквивалентные `i++`/`i += 1` и типы `int/long/size_t/std::size_t`.
3. Тело содержит от 2 до 6 простых assignment statements (`=`, `+=`, `-=`, `*=`, `/=`), без вложенных compound statements, declarations, member access и `++/--` в теле.
4. Array indices состоят только из IV, decimal integers и `+ - * ( )`; другие identifiers в индексах запрещены.
5. Calls/casts ограничены whitelist `abs/cos/double/exp/fabs/float/fmax/fmin/int/log/pow/sin/sqrt/std`; normalized statements не дублируются.

Ranking: ascending `SHA256("isac-rev4-unseen-two-project-holdout-v1" + NUL + complete_loop_bytes)`, tie-break по path/start byte. Выбираются первые **4 loops/project**, максимум 8 пар. Если eligible меньше четырёх, shortfall публикуется без ослабления критериев или ручной замены. Transformation фиксирован как two-pass alternating fission: statements `[0,2,4]` и `[1,3,5]`; выражения, порядок внутри каждой группы, headers и FP contract не меняются, `restrict` не добавляется.

Выбор не использует labels, ожидаемые verdict, SIMD или native outcomes. Ручной отбор удобных случаев запрещён. Все selected loops входят в итоговую таблицу, включая `0/N`, `unknown`, `reference_unavailable` и infrastructure errors.

## 3. Фиксация пар и выполнение

После `selection.json`, но **до certifier**, execution runner и `corpus.json` фиксируют для каждой пары:

- repository, commit SHA, upstream path, function, line/byte range, source/loop SHA-256 и byte-exact extraction;
- полные original/candidate bytes и mechanical groups;
- expected `equivalent`, `non_equivalent` либо `reference_unavailable` и rationale по source semantics;
- valid inputs, observable state и numerical contract;
- отдельно реальные alias-допущения программы и дополнительные ограничения/aliases адаптера;
- native driver, adapter SHA и все declared alias profiles.

Затем один раз выполняются public `certify_fission`, `verify_certificate`, bounded native differential и ExpressionID → optimized LLVM IR → hashed ELF attribution. Публикуются producer statuses, independently replayed statuses и `replayed`, unknown reasons, native mismatches и их входы. Native checksum equality остаётся bounded evidence и не повышает producer verdict. Ненадёжный reference не выбрасывается из выборки.

Для каждого ExpressionID раздельно публикуются:

- strict transition `lost/gained/preserved/unknown` по правилам CFG/path-sensitive evidence;
- emitted packed vector path при сохранённом scalar fallback;
- конкретные LLVM IR и ELF instructions, object hashes и unresolved/mixed provenance.

Главный полезный результат — новая пара с independently replayed `verified` и прослеживаемым SIMD-transition конкретного выражения. Пары с replayed `rejected` и подтверждённым native counterexample также полезны, но учитываются отдельно. Скорость и speedup не измеряются.

## 4. Toolchain и воспроизведение

- Docker image: `hpc-kernel-analyzer-verification:latest`.
- Image ID: `sha256:b99c75a6e1cc54ac26af1d7141e3b5eb6e16bd9cb44fed5f3dfc9455b706b980`.
- Network во время certifier/native/SIMD: `none`; mount `/app`; Linux x86_64; Python `3.11.16`.
- Clang `14.0.6`, GCC `12.2.0`, objdump `2.40`.
- C++17; optimized flags `-O3 -mavx2 -ffp-contract=off`; provenance дополнительно `-gline-tables-only`; sanitizer flags наследуются от зафиксированных runners.
- Fast-math, FMA contraction, новые restrict/aliasing assumptions и изменение FP expressions запрещены.

Команды после freeze:

```bash
python -m eval.expression_study.select_rev4_holdout --output eval/expression_study/results_rev4_holdout
# После фиксации labels/adapters и до результатов:
python -m eval.expression_study.rev4_holdout_study --output eval/expression_study/results_rev4_holdout
# Development regression/native/SIMD:
python -m eval.expression_study.upstream_simd_study --output eval/expression_study/results_upstream_simd_rev4
```

Certifier/native/SIMD команды выполняются в указанном Docker image с `--network none`; выборка и upstream downloads выполняются отдельно до изолированного запуска.

## 5. SHA-256 freeze implementation и runners

| Файл | SHA-256 |
|---|---|
| `Backend/verification/source_fission.py` | `fe15c2d77a95b14773a0c7ad18dfde09e3db8bca618660281a71a6f36739e07e` |
| `Backend/verification/macro_context.py` | `cb7f170c2e6e3c85f1318677ded2d0687c756cdc96c0ab0b5f028c474d08b48d` |
| `Backend/verification/macro_replay.py` | `43667c073275ecae3a129320397c6e835266ccdc3859fee8e3f708f56a71f084` |
| `Backend/verification/fission_certificate.py` | `82da7b144758cbbe89fd4aeebde9565e8046041dea5ebb4909c00f0bf8b560c3` |
| `Backend/verification/certificate_verifier.py` | `1aec1974c8c5dc2fef77eccbd1826f3c62a0a4c5d82b9257072eab42e243774b` |
| `Backend/ast/extractor.py` | `ebb8ed5208df523b5639eab4939c037a1937bea350b7ff11a3ff15a8467e579a` |
| `Backend/verification/expression_provenance.py` | `016142ccd243066f8b694079e1ba3fe7206f5a0221996509dbac3b67a119b6a9` |
| `Backend/verification/loop_versioning.py` | `7ccd0cec077aa1d14020922b4a1629994592911c363a8fecf79fe5f4f0255a95` |
| `eval/expression_study/upstream_simd_study.py` | `52d7399c512f21d824706318678154ddde149cd5b939da628cda932808fa9a96` |
| `eval/expression_study/select_rev4_holdout.py` | `278de9b8f49273d62dea49f2cf3382646d8b41800b0bbc9723ac1c6e14e702dd` |

Итоговый `rev4_holdout_study.py` дополнительно самохешируется в `study.json`; его hash и hashes `selection.json`/`corpus.json` публикуются с фактическими результатами. Диссертация и графики rev4 строятся только из этих данных, без перезаписи rev3.
