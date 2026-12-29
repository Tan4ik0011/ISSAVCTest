# Формальная модель bounded fission certificate ISAC

## 1. Граница утверждения

Метод рассматривает не произвольный C++, а распознанное преобразование одного плоского цикла в конечную последовательность циклов с тождественным normalized header. Префикс и суффикс функции, выражения и iteration domain должны сохраняться. Нераспознанное или неподдержанное преобразование получает `unknown`.

Сертификат имеет `formal_proof=false`: это машинно проверяемый набор bounded evidence, а не механизированное доказательство в Coq/Isabelle и не полное translation validation для C++.

## 2. Состояние и расписание

Пусть `M` — конечное отображение ячеек памяти в значения арифметического типа, `D = {0,…,n−1}` — общий iteration domain. Исходный цикл задаёт для каждой итерации упорядоченную последовательность statements `S = (s0,…,sk−1)`. Fission задаётся разбиением индексов statements на непустые группы `G = (g0,…,gp−1)`; каждый индекс встречается ровно один раз. Candidate выполняет `D × g0`, затем `D × g1` и так далее.

Обозначим `exec(M,S,D)` итоговое состояние исходного расписания, а `exec(M,G,D)` — расписания после fission. Correctness означает равенство наблюдаемого итогового состояния для всех состояний и размеров домена, входящих в явный contract. Emitted SIMD и speedup в это определение не входят.

## 3. Zero-store lemma

**Условия.** Каждый `sj` имеет вид `a[f(i)] = 0` для арифметического destination; вычисление индекса не имеет side effects; statement ничего не читает; отсутствуют `volatile` и пользовательские преобразования. Между исходным циклом и наблюдением после candidate нет новых операций: окружающие tokens совпадают.

**Утверждение.** `exec(M,S,D) = exec(M,G,D)` для любого разбиения и порядка passes, включая произвольное aliasing-отображение destinations в общие ячейки.

**Доказательство.** Каждый statement заменяет значение своей target cell нулём и не зависит от предыдущего состояния. Для любой ячейки, в которую выполняется хотя бы один store, последний store в любом расписании записывает нуль. Ячейки без store не меняются. Порядок нулевых записей в одну aliasing-ячейку не влияет на её итоговое значение. Поскольку side effects индексов, volatile-наблюдения и промежуточные внешние наблюдения исключены, итоговые состояния совпадают. ∎

Лемма не утверждает равенство промежуточных observable states. Поэтому `volatile` и изменение окружающего кода являются отдельными fail-closed условиями.

## 4. Alias read/write counterexample

Пусть statement `r` читает `a[i]`, а statement `w` записывает `b[i]`, причём `a` и `b` могут обозначать одну ячейку. В исходнике `r < w`, а candidate помещает `w` в более ранний pass, чем `r`. Возьмём `n=1`, начальное значение общей ячейки `x0`, пусть `w` записывает ненулевую константу `c`, не зависящую от `a`, а результат `r` сохраняется в отдельную наблюдаемую ячейку. Original наблюдает `c`, candidate — `x0`. При `x0 ≠ c` состояния различаются. Симметрично строится случай обратного изменения порядка.

`restrict` не «улучшается» анализатором: он учитывается только если присутствует в обоих исходниках. Разные normalized indices не объявляются alias без доказательства равенства; анализ остаётся консервативным.

## 5. Loop-carried scalar counterexample

Пусть до обновления `k += c`, `c ≠ 0`, statement использует скаляр `k` в индексе. Original на итерациях использует последовательность `k0, k0+c, k0+2c,…`. Если чтение и обновление разнесены в разные passes и чтение выполняется первым, весь первый pass использует `k0`. Для `n=2`, подходящего непересекающегося расположения ячеек и различимых входных значений получаем разные конечные массивы. Следовательно, такое fission не эквивалентно.

## 6. Soundness и fail-closed свойства

Для каждого decisive verdict существует отдельный `proof_rule_id`:

- `bounded.zero-store-fission.v1` — lemma из раздела 3;
- `bounded.alias-read-write-counterexample.v1` — конкретная модель различающего входа;
- `bounded.scalar-recurrence-counterexample.v1` — конкретная рекуррентная модель;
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

ExpressionID вычисляется от function, domain, predicate, destination, update operator и нормализованной RHS; source line и имя induction variable не входят. Дубликаты удаляются из resolved set и порождают unsupported record. Source→LLVM IR→ELF атрибуция resolved только при согласии operation family и scalar/vector form. Inlining, mixed vector body/scalar epilogue, backend-only vectorization и отсутствие metadata дают `unknown`.

Переход `lost/gained/preserved/unknown` относится к emitted SIMD конкретного ExpressionID. Он не доказывает, что ветка исполняется на всех входах, и не является измерением времени.

## 9. Экспериментальная интерпретация

Construction labels задаются до запуска ISAC и не выводятся из certificate. Полный метод сравнивается с labels; ablation удаляет одно правило. Доля decisive accuracy и end-to-end accuracy различаются: `unknown` не входит в знаменатель первой, но снижает вторую. Wilson interval показывает только binomial uncertainty; основной статистической единицей является family cluster, поэтому дополнительно выполняется family bootstrap. Семь upstream HPC-пар не смешиваются с construction corpus и служат внешним case study.

## 10. Что не доказано

- полнота или soundness для произвольного C++;
- общая эквивалентность при inlining, SLP, exceptions, concurrency и interprocedural effects;
- полнота DWARF или компиляторных remarks;
- статистическая репрезентативность 11 synthetic families и 7 upstream-пар;
- ускорение: timing в рассматриваемом протоколе не измеряется.
