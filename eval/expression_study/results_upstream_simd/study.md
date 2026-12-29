# Сквозной upstream-пример: TSVC_2 s319

Протокол: `upstream-tsvc-s319-fission-simd-v1`
Upstream: `https://github.com/UoB-HPC/TSVC_2`
Commit: `badf9adb2974867ac0937718d85a44dec6dec95a`
SHA-256 upstream `src/tsvc.c`: `456dd573b84b30e6f32c943bb559d80374eec67177de48223e95124a8c3fc627`
SHA-256 извлечённой функции: `675d90d618d568a0ab9ff38ef612a5d8f0d3f24d5f913705965841e1145a0513`
Механические группы fission: `[[0, 2], [1, 3]]`

## Отдельные классы результатов

- Автоматический certificate: **unknown** (`fission_not_recognized`).
- Native differential: **0 расхождений**, 12 выполнений, 0 инфраструктурных ошибок.
- Корректность ограничена попарно непересекающимися массивами; универсальной alias-безопасности нет.
- Измерение ускорения не проводилось.

## ExpressionID → LLVM IR → ELF

| Destination | ExpressionID | Переход | LLVM IR после | ELF после |
|---|---|---|---|---|
| `a` | `expr_7734fab5be2dfd50f7e8` | **gained** (strict: unknown; scalar fallback: True) | `%52 = fadd <8 x float> %42, %48, !dbg !28<br>%53 = fadd <8 x float> %45, %51, !dbg !28` | `fb:	c5 fc 58 04 2e       	vaddps (%rsi,%rbp,1),%ymm0,%ymm0<br>100:	c5 f4 58 4c 2e 20    	vaddps 0x20(%rsi,%rbp,1),%ymm1,%ymm1` |
| `b` | `expr_26b9202f4d910e8ff190` | **gained** (strict: unknown; scalar fallback: True) | `%68 = fadd <8 x float> %59, %64, !dbg !38<br>%69 = fadd <8 x float> %61, %67, !dbg !38` | `11c:	c5 fc 58 04 2f       	vaddps (%rdi,%rbp,1),%ymm0,%ymm0<br>121:	c5 f4 58 4c 2f 20    	vaddps 0x20(%rdi,%rbp,1),%ymm1,%ymm1` |

Сквозной emitted SIMD-результат подтверждён: **true**.
Строгий resolved-переход без scalar fallback подтверждён: **false**.

Emitted-подтверждение требует совпадающего semantic ExpressionID, скалярного resolved original, packed LLVM IR и packed ELF у кандидата, а также явного loop versioning с сохранённым scalar fallback.

## Ограничения

- Полный upstream benchmark wrapper заменён одинаковым минимальным compile shim; операторы внутреннего цикла сохранены byte-exact.
- Не добавлялись `restrict`, pragma, fast-math или FMA; арифметические выражения и домен итераций не менялись.
- Один upstream-case не является unseen-обобщением и не доказывает эффективность на других функциях.
- SIMD в объектном файле не означает выполнение векторного пути на каждом входе и не означает ускорение.
