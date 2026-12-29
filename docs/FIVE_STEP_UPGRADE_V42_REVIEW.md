# ISAC v42 — пять изменений, дополнительное ревью и интерфейс

Дата: 2026-10-14. Изменения внесены и развёрнуты на http://127.0.0.1:8002/.
Web и изолированный runner используют одинаковую implementation SHA256:
`0c9e599c41b4c3d7771863adbb5617f44c72fa3eff3a28395ce817124a0d8a78`.

Текущий TSVC-контроллер остановлен по запросу пользователя. Применена команда паузы
№60, затем завершены только его writer/launcher после проверки отсутствия активных
durable jobs. Монитор `tsvc` остаётся PAUSED. Модель и другие задачи не остановлены.
История, старые исходники, бюджеты и контрольные резервы сохранены. Консистентная
копия SQLite находится в `work/tsvc151-20261011/pre-five-step-v42/sessions.sqlite3`;
там же manifest и копии состояния. Прежняя implementation SHA —
`5fc62d89330c8d3be47e13241111f4a8272f417185c6cb4503ec19939981aab6`.

## Пять выполненных шагов

| Проблема | Итоговое изменение | Проверка |
|---|---|---|
| Tolerance противоречил запрету перестановки FP-арифметики | Отдельный renderer новой opt-in политики строит все инструкции из одного проверенного strict/tolerance контракта; public-special repair guidance также согласована | Контрактные и production prompt регрессии для standard/study профилей |
| Законные shuffle/permute отвергались после macro expansion | Добавлены точные известные SSE/AVX Clang lowerings, включая integer shuffles. Explicit FMA разрешён только при неизменном tolerance-контракте | Положительные/отрицательные validator тесты с настоящими Linux intrinsic headers |
| Поиск повторял похожие C++-варианты | Семейства выбираются по AST исходника; покрываются маршруты C++ и explicit SIMD; повторы меняют действие; ремонт ограничен; после покрытия работают balanced/public-UCB/cost-UCB | Тесты воспроизводимости, стоимости, повторов, покрытия и ограниченного ремонта |
| Структурный разбор был слишком узким | Добавлены ограниченные сертификаты scalar pointwise fission и constant prefix peeling, а также более содержательный reject-only фильтр косметики | Typed trace, alias/dependence/bounds/extra-read/FP-grouping отрицательные регрессии |
| Стоимость была неизвестна, TSVC оставался на 15 samples | Публичные compiler/timing факты, наблюдаемая стоимость запросов, публичный bounded input replay и фактическая адаптация 15→31 | Контролируемые clock/native тесты, equal repetitions/state restoration, ASan replay и запрет закрытого replay |

Новая политика включается явно: `contract_family_routes_v1` + `adaptive_hybrid`.
Сохранённые legacy сессии и fixed controls остаются на записанных политиках.
Порог скорости, CI, CV, NaN/Inf/zero, память, индексы и завершение не ослаблены.
Полное TSVC tolerance-сравнение остаётся с float32 допуском
`abs(candidate-reference) <= 1e-5 + 1e-4*abs(reference)` и отдельными special rules.

Автоматический сертификат не покрывает packed fission, matrix interchange, stable
packing, reductions/argmax и изменение FP-группировки. Эти семейства доступны поиску,
но требуют независимого разбора. Конечные тесты не являются универсальным доказательством.

## Дополнительно найдено и исправлено

- Запрет FP-state обходился через `_mm_setcsr`, alias function pointer и contextual
  inline asm. Запрещены state references, непрямые вызовы и asm; обычные разрешённые
  прямые SIMD вызовы проходят. В сохранённых 905 ревизиях текстовый scan не нашёл
  FP-state/asm сигнатур. Этот scan не переаттестует прежние результаты.
- Public-special и closed qualification entrypoints вызывали strict validator даже
  для tolerance/FMA. Теперь до валидации передаётся тот же закреплённый контракт.
- Численный split-TU адаптер жёстко использовал relaxed flags при переданном strict
  контракте. Теперь реальные reference/candidate/baseline/checker flags берутся из
  контракта; они записываются в результат, v4 timing metadata сохраняется.
- SIMD loads исходника ошибочно блокировали метрику нового SIMD compute. Метрика
  использует исходный packed compute count, с безопасным legacy fallback.
- Неверные/огромные/nonfinite публичные duration/token values не превращаются в
  положительное свидетельство. Closed qualification time не попадает в search cost.
- Смена семейной сессии на несовместимую стратегию отклоняется атомарно, вместо
  сохранения документа, который ломает следующий prompt.
- Старый прогон нельзя случайно возобновить с новой implementation SHA: API требует
  явной границы версии и сохраняет возможность паузы. Второй writer не создан.
- Поздние ответы загрузки TSVC, control history и смены стратегии больше не
  восстанавливают старый исходник/сессию после пользовательской правки.
- Stale heartbeat не объявляет намеренно остановленный контроллер аварией.
- Статический endpoint возвращает bounded AST loop ranges/operations/dependencies;
  schema разрешает новое поле. Рекомендации внутри тела цикла теперь относятся к
  его карточке даже без создания сессии и без модели.
- Устранены три захвата exception variable в callback; проверки `F` на ключевых
  изменённых boundary/service модулях проходят.

## Интерфейс

Сохранены ровно две основные страницы: произвольный код и последний TSVC2-прогон.
Технические настройки/JSON/история свёрнуты. Страница кода показывает память,
FP-операции, тип доступа и зависимости; одинаковый текст рекомендации не повторяется.
Информационные compiler vectorization remarks сохранены отдельно в компактных
details, включая разные GCC vector widths. Первые рекомендации и все серьёзные
замечания видны сразу.

Корректность, SIMD и скорость показаны отдельными карточками. График GCC/Clang
использует одну шкалу, отметку 1×, медиану и доверительный интервал; неизвестные и
устаревшие результаты не изображаются как выигрыш. Ручная правка очищает результат
предыдущей ревизии. В браузере проверены static-only analysis и открытие сохранённого
`s1113` без новых запросов модели или новых бенчмарков.

![Метрики произвольного кода](images/v42-workbench-metrics.png)

![Новый график на сохранённом результате v41, не новая попытка](images/v42-timing-ci.png)

Последний сохранённый tolerance поиск отображается как остановленный: 113/151
функций с primary запросами, 141 primary запрос, 93 control запроса, 10 принятых
преобразований и 6 функций с записанным original-storage ускорением. Это история
прежних реализаций, а не результат новых пяти изменений. Первый проход и старые
accepted не объявлены завершением полного поиска.

## Научный результат этой работы

Подробная гипотеза, обзор близких работ, абляции и transfer-ограничения находятся в
[CONTRACT_FAMILY_METHOD_V42.md](CONTRACT_FAMILY_METHOD_V42.md).

Сделан офлайн preregistration tool `eval/contract_family_study.py`. Сохранён план
`work/tsvc151-20261011/upgrade-v42/contract-family-study-plan.json`: 151 eligible
функция, 302 paired units; один mode/comparator block на функцию. Бюджет учитывает
всю историю и прежние неиспользованные control reservations. На каждой ветви
предусмотрено как минимум четыре запроса после worst-case initial coverage/repair.
План SHA256:
`9ebc4a7e742eea95a118a22ea404ecb88628aa97f75e9a2738ada70b47243023`.

План и JSON-параметры не резервируют новые durable jobs и не запускают эксперимент.
Перед запуском требуется зарегистрировать ветви в shared-budget registry и сверить
свежий бюджет/резервы; этот отчёт не разрешает сброс истории. Collector считает
заявленные investigator records, проверяя SHA, request/execution receipts, flags,
timing protocol и закрытый профиль. Receipt authentication остаётся отдельной
сверкой с durable export. Одинаковый замер с другим названием и нулевые запросы
не считаются новым успехом.

Новизна сформулирована как проверяемый метод и исследовательская гипотеза. Чтобы
подтвердить её для публикации, ещё нужны сравнительный опыт, A/A calibration,
независимый transfer corpus и статистика эффекта. Новая доля успешного ускорения
после правок пока неизвестна. Tolerance для произвольных non-TSVC ядер требует
отдельного численного адаптера; exact generic/matrix пути сохранены.

## Проверки

Завершающие наборы (числа не складываются в количество уникальных тестов):

- Linux isolated intrinsic policy: **78 passed**.
- Linux isolated structural/search/TSVC/generic native integration: **102 passed**.
- Linux final numeric flags, adaptive measurement, replay, specials/contracts: **43 passed**.
- Windows final session/dashboard/control/study/frontend integration: **125 passed**.
- Windows flags/study/frontend verification: **41 passed, 2 skipped**; оба compiler
  skips закрыты отдельными положительными Linux native tests.
- Новые Python модули и v42 тесты: полный настроенный Ruff проходит с отдельным
  исключением `N999` для существующего имени пакета `Backend`.
- В восьми старых изменённых модулях полный Ruff сохраняет **388 findings против
  427 в immutable v41**: преимущественно существующий компактный стиль/line length.
  Эти модули не объявлены полностью lint-clean; полная переукладка старого кода не
  выполнялась. JSON обоих запусков сохранён в `upgrade-v42`.
- Compose config, build и health прошли; web/runner SHA совпадают. После финального
  обновления jobs: 2188 done, 4 interrupted, **0 queued/running**; pipeline процесса нет.
- Browser QA: static metrics/recommendations, две страницы, server-active tolerance
  default, collapsed provenance, сохранённый timing chart, пустой console error log.

Новые измеренные ускорения и новый полный поиск в этой работе не заявляются.
