# Rev4: TSVC_2 s319 — correctness и ExpressionID/SIMD

Протокол: `upstream-tsvc-s319-fission-correctness-simd-v3`
Корректность доказывается только при попарно непересекающихся массивах и exact-FP/no-FMA.
Native differential сравнивает 64-битные контрольные суммы битового состояния; это отдельный bounded test.

| Memory model | Correctness producer | Independent replay | Native mismatches | Destination | Strict SIMD | Emitted SIMD | Scalar fallback | Packed ELF |
|---|---|---|---:|---|---|---|---|---|
| pointer_adapter | verified | verified (replayed=True) | 0 | `a` / `expr_7734fab5be2dfd50f7e8` | unknown | gained | True | `fb:	c5 fc 58 04 2e       	vaddps (%rsi,%rbp,1),%ymm0,%ymm0<br>100:	c5 f4 58 4c 2e 20    	vaddps 0x20(%rsi,%rbp,1),%ymm1,%ymm1` |
| pointer_adapter | verified | verified (replayed=True) | 0 | `b` / `expr_26b9202f4d910e8ff190` | unknown | gained | True | `11c:	c5 fc 58 04 2f       	vaddps (%rdi,%rbp,1),%ymm0,%ymm0<br>121:	c5 f4 58 4c 2f 20    	vaddps 0x20(%rdi,%rbp,1),%ymm1,%ymm1` |
| aligned_arrays | verified | verified (replayed=True) | 0 | `a` / `expr_7734fab5be2dfd50f7e8` | gained | unknown | False | `3d:	c5 fc 58 14 3a       	vaddps (%rdx,%rdi,1),%ymm0,%ymm2<br>42:	c5 f4 58 5c 3a 20    	vaddps 0x20(%rdx,%rdi,1),%ymm1,%ymm3` |
| aligned_arrays | verified | verified (replayed=True) | 0 | `b` / `expr_26b9202f4d910e8ff190` | gained | unknown | False | `53:	c5 fc 58 04 32       	vaddps (%rdx,%rsi,1),%ymm0,%ymm0<br>58:	c5 f4 58 4c 32 20    	vaddps 0x20(%rdx,%rsi,1),%ymm1,%ymm1` |

Главный критерий correctness + SIMD на одной паре: **true**.
Выбранный вариант: `pointer_adapter`; роль: development-пример, не transfer hold-out.

## Регрессия фактической границы

Нативно наблюдено 2 против 0: **true**; наблюдения: `{'Clang -O3 exact-FP': {'original_sum': '2', 'candidate_sum': '0'}, 'GCC -O3 exact-FP': {'original_sum': '2', 'candidate_sum': '0'}}`.

| Случай | Producer | Independent replay |
|---|---|---|
| `same_data_dependent_bound` | unknown | unknown (replayed=False) |
| `undef_redefine_data_dependent_bound` | unknown | unknown (replayed=False) |
| `candidate_changed_bound` | unknown | unknown (replayed=False) |
| `second_pass_changed_bound` | unknown | unknown (replayed=False) |

Измерение ускорения не проводилось. Emitted SIMD не означает выполнение векторного пути на каждом входе.