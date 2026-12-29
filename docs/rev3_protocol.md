# ISAC rev3: замороженный протокол верификации

Дата фиксации: 2026-12-28. Базовая ревизия: `6998a9070fa4b59ea84dc076ee5d8be596c3c9d5`.

Этот документ фиксирует правила и экспериментальный протокол **до первого запуска post-freeze NPB hold-out**. После протокольного коммита изменение semantic-правил, corpus selection, ground-truth labels, native drivers или способа агрегации требует новой ревизии протокола и нового, ранее не использованного hold-out. Редактура диссертации, генерация рисунков и добавление отчётов сами по себе правил не меняют.

## 1. Область результата

- Схема сертификата: `isac.fission-certificate.v3`.
- Producer policy: `fission_expression_certificate_v3`.
- Independent replay policy: `isac-independent-bounded-replay-v2`.
- Решения `verified` и `rejected` выдаются только перечисленными ниже bounded-правилами; при недоказанных premises результат `unknown`.
- Integrity (`valid`) и независимое воспроизведение семантического решения (`replayed`) публикуются раздельно.
- `formal_proof=false`: это конструктивные bounded source-доказательства и контрпримеры для поддерживаемой C++17-грамматики, а не механизированное доказательство общей эквивалентности C++.
- Correctness, emitted SIMD и measured speedup — три отдельных результата. SIMD-path evidence не утверждает фактическое выполнение векторного пути и не является измерением ускорения.

## 2. Замороженные decisive-правила

1. `bounded.zero-store-fission.v2` — полное statement-fission совпадение, одинаковые домены, standalone-проходы в одной области функции, безусловные нелетучие записи нуля, доказанная неизменность фактической границы.
2. `bounded.alias-read-write-counterexample.v2` — допустимый same-cell alias и конструктивный вход с наблюдаемой разницей на выходе; restrict и недоказанная видимость результата запрещают `rejected`.
3. `bounded.scalar-recurrence-counterexample.v2` — разнесённые loop-carried scalar update/read с достижимым двухитерационным входом и наблюдаемой разницей.
4. `bounded.disjoint-coupled-reduction-fission.v1` — только расписание `[[0,2],[1,3]]`, пять попарно непересекающихся массивов, сохранённый порядок `a[0],b[0],...`, local zero-initialized reduction, exact-FP/no-FMA, буквальная граница 32000.

Для object-like macro-bound producer и independent verifier сравнивают полные replacement-list в обеих translation units. Одинаковый список должен сводиться к одному десятичному целому literal; `#define LEN_1D 32000 * (a[0] == 0)` и несовпадающие `32000`/`31999` дают `unknown/effective_loop_bound_not_proven`.

SIMD-versioning принимается только при принадлежности pointer checks, conditional branch, vector и scalar blocks одной функции и исследуемому циклу. Комментарии, соседняя функция и соседний цикл не образуют evidence. Связь ExpressionID → optimized LLVM IR → hashed ELF object сохраняется в provenance.

## 3. Зафиксированные regression gates

- Все ранее воспроизведённые ложные решения: изменение `n` через `a = &n`, потеря области `if`, `if (*a)`, повторное `k = 0`, ранний `return`, затирание после цикла, чтения в индексах, dereference, тождественные скалярные обновления.
- Положительный контроль `s319`: producer `verified`, independent replay `verified/replayed=true`.
- Одинаковый data-dependent macro в обеих версиях `s319`: `unknown` у producer и verifier.
- Изменение macro только у кандидата `32000 → 31999`: `unknown` у producer и verifier.
- Нативный регрессионный вход на пяти непересекающихся массивах: original sum `2`, candidate sum `0`, Clang и GCC.
- Targeted gate перед фиксацией: **87 passed, 1 skipped**; пропущенный Windows Clang smoke заменён фактическим Linux native run, а не засчитан как passed.
- Ruff изменённых semantic-файлов с единственным исключением существующего baseline `N999`: passed; `git diff --check`: passed.

## 4. Корпуса и split

| Корпус | Роль | SHA-256 файла |
|---|---|---|
| `adversarial_corpus.json` (`v5`) | adversarial/development validation, не unseen external evidence | `09f54967eaa1ab0e2a8c132e6e662c3859847ab32cbf38f370f33444b53631ae` |
| `real_corpus.json` (`v2`) | ранее собранный реальный корпус, пересчёт текущих правил | `e10140c9e61c95d5046e0b74547908d1b3af782e2c672125531b68c55fb7086d` |
| `hpc_corpus.json` (`v3`) | commit-pinned HPC case study | `3782941e0d51ec5a828b158838dcac5b73f455e7ad0f07eb2abefc77c754e6be` |
| `sources/manifest.json` | фиксация upstream source snapshots | `acd85c194c9838dd2398644243f9d581bb44f515cb0cd85d2ec848bec1fb4124` |

- Split seed: `isac-adversarial-v5-frozen`; hold-out fraction: `0.25`.
- Split до certificates, целые family/source leakage groups, стратификация construction strata; labels и verdicts в выборе не участвуют.
- Для v5 публикуются фактические unique pairs, decisive, independently replayed decisive, false verified, false rejected и missed verified; старые `784 + 100` автоматически не переносятся.
- Байтовые duplicate pairs запрещены. Family-cluster bootstrap: seed `20261228`, 2000 resamples, центральные 95 % с линейной интерполяцией percentile `0.025` и `0.975`.
- При нуле decisive coverage равно `0`, accuracy и её интервал — `n/a`, а не 100 % или 0 %.

## 5. Post-freeze NPB hold-out

Runner `external_holdout_study.py` до исполнения фиксирует пять loops из одного pinned `NPB-CPP/NPB-SER/CG/cg.cpp`, mechanical groups, labels и rationale. `s319`, synthetic corpus и известные контрпримеры использовались при разработке и **не считаются transfer hold-out**.

Для каждой пары выполняются public `certify_fission`, `verify_certificate` и bounded native differential. Реальная NPB-программа рассматривается с disjoint array objects. Adapter допускает только явно объявленные identical-base aliases; shifted overlaps запрещены и не тестируются. Alias executions агрегируются отдельно от обычных входов.

Это пять function/loop-level случаев одного upstream-файла, не широкая генерализация и не независимая человеческая разметка. Любые ложные решения публикуются без подгонки правил.

## 6. Native и численные контракты

- Docker image: `hpc-kernel-analyzer-verification:latest`.
- Image ID / digest: `sha256:b99c75a6e1cc54ac26af1d7141e3b5eb6e16bd9cb44fed5f3dfc9455b706b980`.
- Network: `none`; repository mount: `/app`; platform: Linux x86_64; Python `3.11.16`.
- Clang: Debian clang `14.0.6`; GCC: `12.2.0`; objdump: GNU Binutils `2.40`.
- Optimized flags: `-O3 -mavx2 -std=c++17 -ffp-contract=off`; provenance дополнительно `-gline-tables-only`.
- ASan/UBSan используют зафиксированные flags runners. Fast-math и новые restrict/alias assumptions запрещены.
- Native differential сравнивает равенство 64-bit checksum битового состояния на bounded входах; это не cell-by-cell доказательство и не general formal proof. Нативный `s319` counterexample дополнительно выводит десятичные scalar values `2` и `0`.
- Speedup не измеряется.

## 7. Хеши замороженной реализации и runners

| Файл | SHA-256 |
|---|---|
| `Backend/verification/source_fission.py` | `ac2dbca275f0e9057de1d01f19972dd44472a445dd4a73509b874e1f55f7f70a` |
| `Backend/verification/fission_certificate.py` | `631ed75afadfc1430adf196b2b3f0363223cdfd3572d5ca567c1cf8aed88be63` |
| `Backend/verification/certificate_verifier.py` | `0955bf04188438df5b15e5f1de0ff2f9250186cdaba54ad82f00ddbea95dd47b` |
| `Backend/verification/expression_provenance.py` | `016142ccd243066f8b694079e1ba3fe7206f5a0221996509dbac3b67a119b6a9` |
| `Backend/verification/loop_versioning.py` | `7ccd0cec077aa1d14020922b4a1629994592911c363a8fecf79fe5f4f0255a95` |
| `Backend/verification/experiment_matrix.py` | `34283f9402373ac5b4833594bec70586b06ad1f66026444978fdc6b4f80bf8fa` |
| `eval/expression_study/build_adversarial_corpus.py` | `68924118ddaa9b60c3675ec43ce96415ea70e0d1bfc107eb5a8767f42e72c875` |
| `eval/expression_study/upstream_simd_study.py` | `a720ee9368ad4934083a8510bb186e1aa01ef697bab4e89d413cc89405ed1c3f` |
| `eval/expression_study/construction_native_validation.py` | `5d6134a39026fa0cf708fb2450a81783074982da2fc6f3dbf288bf4caec31ed1` |
| `eval/expression_study/hpc_native_validation.py` | `f43a2bce494a051747811ef93dd0054d946b9143e47c1c463d3cce6c83524761` |
| `eval/expression_study/external_holdout_study.py` | `c52c92f936c551df3e932f8410ab34b9b8e7223946d1cab0e26886a8c8f1efb9` |

Development evidence `results_upstream_simd_rev3` уже получен: обе memory models имеют independently replayed `verified`, zero native mismatches и emitted packed `vaddps`; pointer adapter сохраняет scalar fallback и даёт emitted `gained`, aligned arrays даёт strict `gained`. Это evidence на development case, а не результат переноса на unseen corpus.
