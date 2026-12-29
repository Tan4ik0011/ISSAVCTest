# ISAC rev4: единый числовой отчёт

Base: `4d5f2ea7bf746a28b6770ecaa1a9d0b8c98cf293`; freeze: `da684f31d196321b6073b46566903226e6ca51a1`.
Rev3 и её исходные отчёты не перезаписывались. Все новые рисунки и числовые утверждения rev4 читают этот summary.

## 1. Фактическая граница цикла

| Контроль | До rev4 | После rev4: producer / independent verifier |
|---|---|---|
| Неизменённый s319, LEN_1D=32000 | verified / replayed verified | verified / verified, replayed=True |
| Одинаковая data-dependent граница | не засчитывалась как доказанная | unknown / unknown |
| #define 32000 → #undef → #define (32000 * (a[0] == 0)) | verified / verified, replayed=True | unknown / unknown |
| Только candidate 32000 → 31999 | verified у producer; independent verifier не подтверждал | unknown / unknown |
| Изменение только перед вторым проходом | не покрывалось | unknown / unknown |
| Другое значение в #if 0 | не покрывалось | verified / replayed verified (tests/test_macro_bound_rev4.py) |
| Header/CLI bound; missing или wrong replay context | не проверялось independent replay | verified при том же context; unknown при missing/wrong context |
| Forged positive certificate | подтверждался для macro-контрпримера | integrity/semantic disagreement, unknown |

Pre-fix Clang и GCC на пяти непересекающихся массивах с `c[0]=1` вернули original `2`, candidate `0`. Post-fix оба модуля возвращают `unknown`; forged positive также не подтверждается.

## 2. Development `s319`: correctness и SIMD

| Memory model | Producer | Independent replay | Native | Strict SIMD | Emitted SIMD |
|---|---|---|---|---|---|
| aligned_arrays | verified | verified (replayed=True) | 12 executions, 0 mismatches | ['a', 'b'] | no emitted gained |
| pointer_adapter | verified | verified (replayed=True) | 12 executions, 0 mismatches | no strict gained | ['a', 'b'] |

`s319` использован при разработке правила и не является transfer evidence. Pointer adapter сохраняет scalar fallback; aligned arrays дают strict `gained` для `a` и `b`.

## 3. Действительно новые проекты после freeze

| Проект | Commit | Eligible | Selected | Shortfall |
|---|---|---:|---:|---:|
| miniAMR | `635fef2f83558f09805725428daf366c32428d0c` | 0 | 0 | 4 |
| miniAero | `66f204e8074703c6f791785dfede05368c0b943f` | 1 | 1 | 3 |

| Project / function / lines | Expected | Producer | Independent replay | Ordinary / alias mismatches | Strict SIMD | Emitted SIMD | Verified+SIMD |
|---|---|---|---|---:|---|---|---|
| miniAero / `setupCommunication` / 389–392 | equivalent | unknown | unknown (replayed=False) | 0 / 0 | no ExpressionID | no ExpressionID | False |

Выбрано **1** пар. Independently replayed decisive: **0**; independently replayed verified: **0**; verified+SIMD: **0**.
Native: **40** ordinary + **8** adapter-alias executions; mismatches **0 / 0**; infrastructure errors **0**.
ExpressionID для выбранного integer-reduction loop не сформированы: strict и emitted SIMD transitions отсутствуют. Это не нулевое число векторных инструкций в объектном файле, а отсутствие прослеживаемого expression-level перехода.

### Технический повтор

Первый запуск сохранён отдельно: 4 infrastructure errors из-за попытки компоновщика записать executable в уже существующие provenance directories `original` и `candidate`. Исправлено только размещение temporary native executables. Semantic cases, labels, inputs, selection и rules не изменены: **True**. Итоговый запуск не содержит infrastructure errors.

## 4. Вывод

Ложный `verified` для фактической macro-границы устранён. На ранее не виденных парах независимо подтверждённый полезный verified с прослеживаемым SIMD получен на **0 из 1**. Малая выборка — результат заранее зафиксированных критериев; shortfall не восполнялся вручную. Speedup не измерялся.
