# Формальная модель bounded fission certificate ISAC

## 1. Граница утверждения

Метод рассматривает не произвольный C++, а распознанное преобразование одного плоского цикла в конечную последовательность циклов с тождественным normalized header. Префикс и суффикс функции, выражения и iteration domain должны сохраняться. Нераспознанное или неподдержанное преобразование получает `unknown`.

Сертификат имеет `formal_proof=false`: это машинно проверяемый набор bounded evidence, а не механизированное доказательство в Coq/Isabelle и не полное translation validation для C++.

## 2. Состояние и расписание

Пусть `M` — конечное отображение ячеек памяти в значения арифметического типа, `D = {0,…,n−1}` — общий iteration domain. Исходный цикл задаёт для каждой итерации упорядоченную последовательность statements `S = (s0,…,sk−1)`. Fission задаётся разбиением индексов statements на непустые группы `G = (g0,…,gp−1)`; каждый индекс встречается ровно один раз. Candidate выполняет `D × g0`, затем `D × g1` и так далее.

Обозначим `exec(M,S,D)` итоговое состояние исходного расписания, а `exec(M,G,D)` — расписания после fission. Correctness означает равенство наблюдаемого итогового состояния для всех состояний и размеров домена, входящих в явный contract. Emitted SIMD и speedup в это определение не входят.

## 3. Zero-store lemma

**Условия.** Каждый `sj` имеет вид `a[f(i)] = 0` для арифметического destination-параметра; `f(i)` принадлежит whitelist арифметики локальной целочисленной induction variable и констант, ничего не читает и не имеет side effects; RHS ничего не читает; отсутствуют `volatile` и пользовательские преобразования. Между исходным циклом и наблюдением после candidate нет новых операций: окружающие tokens совпадают.

**Утверждение.** `exec(M,S,D) = exec(M,G,D)` для любого разбиения и порядка passes, включая произвольное aliasing-отображение destinations в общие ячейки.

**Доказательство.** Каждый statement заменяет значение своей target cell нулём и не зависит от предыдущего состояния. Для любой ячейки, в которую выполняется хотя бы один store, последний store в любом расписании записывает нуль. Ячейки без store не меняются. Порядок нулевых записей в одну aliasing-ячейку не влияет на её итоговое значение. Поскольку side effects индексов, volatile-наблюдения и промежуточные внешние наблюдения исключены, итоговые состояния совпадают. ∎

Лемма не утверждает равенство промежуточных observable states. Поэтому `volatile` и изменение окружающего кода являются отдельными fail-closed условиями.

## 4. Alias read/write counterexample

Пусть statement `r` читает `a[i]`, а statement `w` записывает `b[i]`, причём `a` и `b` могут обозначать одну ячейку. В исходнике `r < w`, а candidate помещает `w` в более ранний pass, чем `r`. Возьмём `n=1`, начальное значение общей ячейки `x0`, пусть `w` записывает ненулевую константу `c`, не зависящую от `a`, а результат `r` сохраняется в отдельную наблюдаемую ячейку. Original наблюдает `x0`, candidate — `c`. При `x0 ≠ c` состояния различаются. Симметрично строится случай обратного изменения порядка. Обе реализации требуют ровно два statements, видимое прямое чтение (возможно, с добавлением константы) и константную запись, чтобы исключить маскировку результата другими эффектами.

`restrict` не «улучшается» анализатором: он учитывается только если присутствует в обоих исходниках. Разные normalized indices не объявляются alias без доказательства равенства; анализ остаётся консервативным.

## 5. Loop-carried scalar counterexample

Пусть до единственного обновления `k op= c` statement напрямую использует целочисленный скаляр `k` в индексе или RHS наблюдаемой записи. Обновление обязано быть определённым в 32-bit int: исключены signed overflow, деление на нуль и тождественный результат. Original на итерациях использует последовательность состояний `k0,k1,k2,…`. Если чтение и обновление разнесены в разные passes, reader либо весь выполняется при `k0`, либо наблюдает состояние после update-pass. Для `n=2`, подходящего расположения ячеек и различимых входных значений получаем разные конечные состояния. Два statements в правиле исключают последующую маскирующую запись.

## 6. Soundness и fail-closed свойства

Для каждого decisive verdict существует отдельный `proof_rule_id`:

- `bounded.zero-store-fission.v2` — lemma из раздела 3 с whitelist индексов и явным induction domain;
- `bounded.alias-read-write-counterexample.v2` — конкретная модель различающего входа с видимым чтением и константной записью;
- `bounded.scalar-recurrence-counterexample.v2` — конкретная модель с определённым нетождественным целочисленным обновлением;
- `bounded.fp-order-expression.v1` — независимый bounded FP trace, order analysis и ExpressionID, без расширения на произвольный C++.

Если обязательное evidence отсутствует, source hashes не совпадают, ExpressionID неоднозначен, domain изменён, provenance неполон или компилятор вернул unsupported, verdict должен быть `unknown`. Таким образом, fail-closed означает отсутствие положительного решения без полного набора premise records; это не утверждение о полноте распознавателя.

## 7. Независимый replay

`Backend/verification/certificate_verifier.py` не импортирует producer policy, AST extractor или FP audit. Отдельный scanner повторно распознаёт complete fission и воспроизводит только три первых bounded-правила. Проверяются:

1. schema/policy и SHA-256 обеих исходных ревизий;
2. SHA-256 канонического evidence payload;
3. запрет `formal_proof=true`;
4. повторный semantic verdict для поддержанного правила.

Подмена verdict вместе с пересчётом hash обнаруживается семантическим replay. Для generic FP certificate независимый verdict остаётся `unknown`: integrity подтверждена, но независимое semantic replay не выдумывается.

## 8. ExpressionID и SIMD

ExpressionID вычисляется от function, domain, predicate, destination, update operator и нормализованной RHS; source line и имя induction variable не входят. Дубликаты удаляются из resolved set и порождают unsupported record. Source→LLVM IR→ELF атрибуция resolved только при согласии operation family и scalar/vector form. Inlining, mixed vector body/scalar epilogue, backend-only vectorization и отсутствие metadata дают `unknown` в строгом `simd_transitions`.

Для loop versioning отдельный `emitted_simd_transitions` требует resolved scalar original, совпадающий ExpressionID, packed IR/ELF candidate, scalar fallback и Clang markers `LVerDomain`, pointer range checks и `llvm.loop.isvectorized`. Он подтверждает emitted vector-path gain, но не повышает strict transition и не correctness verdict. Для частично поддержанных mixed scalar/array loops Effect IR помечает исключённые statements как `partial_effects_unsupported_statements_excluded`: provenance допускается, полный fission correctness остаётся `unknown`.

Переход `lost/gained/preserved/unknown` относится к emitted SIMD конкретного ExpressionID. Он не доказывает, что ветка исполняется на всех входах, и не является измерением времени.

## 9. Экспериментальная интерпретация

Construction labels задаются до запуска ISAC и не выводятся из certificate. Полный метод сравнивается с labels; ablation фактически повторно запускает producer с отключённым правилом. Доля decisive accuracy и end-to-end accuracy различаются: `unknown` не входит в знаменатель первой, но снижает вторую. При отсутствии decisive-решений accuracy не определена. Wilson interval показывает только binomial uncertainty; дополнительно выполняется family bootstrap. Adversarial v5, сквозной TSVC case и post-freeze NPB hold-out сообщаются раздельно; пять NPB `unknown` означают нулевое внешнее coverage, а не пять правильных или ошибочных decisive-решений.

## 10. Что не доказано

- полнота или soundness для произвольного C++;
- общая эквивалентность при inlining, SLP, exceptions, concurrency и interprocedural effects;
- полнота DWARF или компиляторных remarks;
- статистическая репрезентативность 28 adversarial families, одного TSVC loop и пяти NPB loops;
- ускорение: timing в рассматриваемом протоколе не измеряется.
