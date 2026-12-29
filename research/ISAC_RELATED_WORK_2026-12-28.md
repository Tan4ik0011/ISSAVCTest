# Проверка научной новизны ISAC

Дата фиксации обзора: 2026-12-28. Обзор ограничивает формулировки новизны; он не является систематическим обзором всех публикаций.

## Результат позиционирования

Не новы сами по себе translation validation, loop fission, dependence analysis, bounded verification, differential/metamorphic testing и использование LLM для генерации SIMD-кода. Защищаемая ниша ISAC:

> специализированный fail-closed evidence certificate, соединяющий bounded source-fission correctness, стабильный семантический ExpressionID и парные переходы Source → LLVM IR → ELF SIMD для исходного выражения, независимо от способа генерации кандидата.

Корректная формулировка: **в рассмотренных работах не обнаружена такая комбинация как центральная единица результата**. Формулировки «впервые в мире», «доказывает произвольный C++» и «гарантирует ускорение» запрещены.

## Ближайшие работы

| Работа | Что уже сделано | Принципиальное отличие ISAC |
|---|---|---|
| Pnueli, Siegel, Singerman, TACAS 1998, [DOI](https://doi.org/10.1007/BFb0054170) | Translation validation | ISAC не претендует на изобретение TV; добавляет expression-level SIMD certificate |
| Necula, PLDI 2000, [DOI](https://doi.org/10.1145/349299.349314) | Проверка оптимизирующей компиляции | Другой уровень и другая единица атрибуции |
| Zuck et al., FMSD 2005, «Translation and Run-Time Validation of Loop Transformations» | Проверка преобразований циклов | Fission и порядок зависимостей не новы |
| Alive2, PLDI 2021, [DOI](https://doi.org/10.1145/3453483.3454030) | Bounded translation validation LLVM IR | Не восстанавливает Source→machine ExpressionID; возможен независимый IR oracle |
| LLM-Vectorizer, CGO 2025, [DOI](https://doi.org/10.1145/3696443.3708929) | SIMD intrinsics, checksum + Alive2 | Верифицирует IR/функцию, а не потерю SIMD конкретного исходного выражения |
| VecTrans, [arXiv:2503.19449](https://arxiv.org/abs/2503.19449) | Source-to-source + Alive2 | Основная единица — преобразование кода, не paired expression provenance |
| CoV, CGO 2026, [DOI](https://doi.org/10.1109/CGO68049.2026.11395240) | LLM-оптимизация, проверка и runtime fallback | Нельзя называть ISAC первой безопасной LLM-оптимизацией |
| METALoc, PLDI 2025, [DOI](https://doi.org/10.1145/3729267) | Ошибки Preserve/Merge/Drop debug locations | Подтверждает необходимость fail-closed provenance |
| Assaiante et al., ASPLOS 2023, [DOI](https://doi.org/10.1145/3575693.3575720) | Дефекты debug info, отсутствие универсального oracle полноты | DWARF сам по себе не доказательство; `unknown` обязателен |
| Maleki et al., PACT 2011, [DOI](https://doi.org/10.1109/PACT.2011.68) | TSVC, 151 цикл | Синтетика не заменяет реальные HPC-ядра |
| Chen et al., CSUR 2018, [DOI](https://doi.org/10.1145/3143561) | Метаморфные отношения и oracle problem | Construction labels и upstream case study должны оставаться раздельными |

Дополнительные первичные материалы: [LLVM Source Level Debugging](https://llvm.org/docs/SourceLevelDebugging.html) — оптимизация может терять отладочную информацию, одна инструкция имеет одну debug location; [RL-assisted Loop Distribution, LLVM-HPC 2022](https://ieeexplore.ieee.org/document/10026979) — выбор fission по dependence graph также не нов.

## Сравнение гарантий

| Подход | Correctness | SIMD-атрибуция | Неподдержанное | Performance |
|---|---|---|---|---|
| Alive2 | bounded LLVM IR | нет source→ELF ExpressionID | limits/unsupported | не основная гарантия |
| LLM-Vectorizer | IR + тесты | функция/IR | зависит от oracle | измеряется |
| VecTrans | IR + тесты | преобразование/функция | зависит от Alive2 | измеряется |
| CoV | статическая + runtime проверка | цикл/оптимизация | speculative fallback | измеряется |
| ISAC | bounded source fission/FP + отдельный differential | исходное выражение → IR → ELF | явный `unknown` | отдельно; в текущем протоколе не измеряется |

## Требования к защите новизны

1. Producer и независимый verifier сертификата разделены; integrity hash не считается семантическим доказательством.
2. Поддерживаемый мини-язык, допущения, правило и counterexample записаны в сам сертификат.
3. Construction-labeled мутанты оцениваются относительно своих labels, а не относительно verdict полного сертификата.
4. Семь upstream-пар — отдельный внешний case study; их нельзя смешивать с синтетическими процентами.
5. Correctness, emitted SIMD и speedup не объединяются в один показатель.
6. `formal_proof=false`, пока нет механизированного доказательства; используется термин **bounded source proof certificate**.
