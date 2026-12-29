# Готовность ISAC v42 к прогону: дополнительные блокеры

Дата: 2026-10-14. Решение: полный прогон пока не запускать. Backend/web/runner
развёрнуты и совпадают с проверенной implementation SHA
`0c9e599c41b4c3d7771863adbb5617f44c72fa3eff3a28395ce817124a0d8a78`.
Контроллер и heartbeat остаются на паузе (command 60). Этот аудит не менял код,
историю, бюджеты и runtime; модель и новые native benchmarks не запускались.
Изменён только этот отчёт.

Это дополнительная проверка после FIVE_STEP_UPGRADE_V42_REVIEW.md. Пять механизмов
реализованы, но оставшиеся дефекты и интеграция не позволяют считать полный TSVC
запуск готовым. Прежний offline study plan нельзя использовать без пересчёта.

## Обязательно до полного поиска

### 1. Исправить семантику структурных сертификатов

Подтверждены две ошибки существовавшего ещё в v41 trace engine; новые семейства v42
расширяют область его применения:

- `Backend/structural_audit.py:49`: implicit float→integer conversion может сниматься
  как UNEXPOSED_EXPR; `:237` initializer локального значения записывается без его
  объявленного типа. Fission с `int t=b[i]` принимается как эквивалент float вычислению.
  При b[0]=0.75 источник `(float)b[0]*2` даёт 1.5, кандидат — 0. Аналогично short/bool
  и другие интегральные типы. Исправить typed conversions во всех trace consumers
  либо отклонять неподдержанные преобразования; добавить отрицательные регрессии.
- `Backend/structural_audit.py:535` и SIMD pointer branch `:186`: affine адресная
  алгебра не всегда проверяет промежуточные signed integer operations. Unroll с
  индексом `i+1+2147483647-2147483647` получает accepted, хотя при i=0 возникает
  `1+INT_MAX` и UB. Нужны интервалы для scalar/vector/tail адресных выражений.

Подтверждена ложная выдача структурного accepted, а не прохождение полного
native/qualification/confirmation контура. Дифференциальные тесты и UBSan обычно
отсеют эти примеры, но это не исправляет дефект сертификата.

### 2. Исправить экспорт резервов и пересчитать план

`upgrade-v42/freeze_upgrade.py:20` читает `cases[].ablation_reserved_requests`.
`Backend/tsvc_dashboard.py:166` отдаёт сохранённое поле строки, которое сейчас везде
равно нулю. Авторитетный `request_budget(...).reserved_for_controls` отличается.

Read-only пересчёт по резервной SQLite и сохранённым метаданным выявил 214 ещё
зарезервированных запросов у 10 функций. Из-за неверного экспорта текущий offline
план распределяет на этих функциях суммарно на 208 запросов больше допустимого
остатка с учётом прежних резервов. Например, s1113: spent=30, reserved=18;
новым двум ветвям доступно 26+26, а в плане записано 35+35.

Нужно экспортировать действительные резервы, отклонять неизвестную историю,
перегенерировать план и проверить сумму spent+old reservations+new allocations<=100.
Регрессия должна специально покрывать расхождение сохранённого поля и live budget.
Новые allocations пока существуют только в JSON, реальный бюджет не был потрачен.

### 3. Подключить метод к контроллеру и оформить границу версии

`work/tsvc151-20261011/run.py:127` создаёт сессии без search_policy/family_scheduler.
Все 151 tolerance row без маркера; 113 уже существующих сессий остаются legacy.
Поэтому обычное продолжение adaptive_hybrid не включает contract_family_routes_v1.

Действующие plan/state/controller hashes закреплены за v41 `5fc62d89...`.
Проверки run.py:33, ablation.py:52 и review_watch.py:13 остановят новую реализацию.
Необходимо создать миграцию с immutable source snapshot, controller/timing hashes,
номером первой новой попытки, явным включением политики и сохранением старой истории.
Простая подмена SHA не является корректной границей эксперимента.

Незакрытые v41 controls нельзя продолжить изменённым verifier/таймером и объявить
одной замороженной выборкой: strict controls 2/40 (s122 review pending), tolerance
controls 0/40, mode comparison 0/20; primary pending s351/s1351. Их историю и
оставшиеся резервы нужно явно отделить от нового опыта.

### 4. Защитить единственного writer и паузу

В pipeline.py есть threading lock heartbeat, но нет межпроцессного lease/mutex.
Он должен исключать второй writer до любого изменения состояния.
Первоначальный strict traversal на round=1 запускается до обработки global pause.
Нужно применить pause/mode перед любым traversal, добавить тесты второго writer,
паузы первого прохода и корректного восстановления после падения.
Сохранённый root cursor уже round=2, поэтому дефект первого прохода касается
свежего запуска, а не именно нынешнего остановленного курсора.

### 5. Провести калибровку и ограниченный сквозной пилот

Адаптация 15→31 и held-out replay gates проверены, но аппаратной A/A-калибровки
нового протокола нет. Synthetic clock tests проверяют расписание, а не смещение CPU.
Discovery/confirmation используют одинаковую default odd order phase (seed17).
Нужны отдельная counterbalanced order phase при одинаковых входах и A/A на
текущих flags/storage/CPU; затем короткий пилот, включающий обычный путь, fission,
shuffle/FMA, repair, review pending, restart/pause и confirmation.

Для planned profiles и repair prompts нужно также проверить действительный
tokenizer/chat template без генерации. При context16384/max_output8192 текущая
предварительная проверка допускает 7936 input tokens; она токенизирует role/content
конкатенацию, а не точную серверную chat template.

## Дополнительно до сравнительного опыта для публикации

- Реализовать executor 302 planned units и durable unit↔session↔attempt registry.
  Сейчас contract_family_study.py строит план и inventory, но не выполняет его.
  Незарегистрированный SID в session_budget.py:43 получает обычный per-session
  бюджет, без lifetime истории функции. Ветви должны регистрироваться до генерации.
- Сохранять SHA-bound generation/native execution receipts до spool cleanup.
  benchmark_queue.py создаёт job id, но возвращает result без него и удаляет spool
  файлы. Session export не создаёт требуемые исследовательским collector receipts.
  original_confirmation принимает даже две одинаковые копии reports как две серии;
  реальный сервис запускает новый job, но сохранённое доказательство этого не проверяется.
  Новые ветви должны отвергать повторный execution id; старые записи помечать legacy.
- Реализовать authenticated terminal outcomes, request/token/time accounting,
  paired bootstrap и Holm correction. summarize пока возвращает asserted inventory.
  Текущие primary contrasts: 39 функций на режим, secondary:37 strict/36 tolerance.
  Это не 151 пар на каждый контраст; power analysis ещё отсутствует.
- Проверять типы входных records: строка вместо confirmation.measurement_protocol
  сейчас приводит к AttributeError, а не invalid-evidence verdict.
- Закрепить model artifact/build, context/output/thinking settings, compiler/hardware
  версии и CPU policy. Для обобщения нужен независимый заранее выбранный transfer
  corpus. Текущий blocked-mode design оценивает scheduler effects, не причинный
  strict/tolerance эффект и не вклад каждого из пяти изменений отдельно.

## Полученные проверки

Три ограниченных независимых агента: controller explorer, numeric reviewer,
scientific integration reviewer. Pure/targeted pytest: numeric 67 passed,
8 native-only skipped; study/session policy 13 passed. Новые counterexamples
воспроизведены на AST/trace уровне без native исполнения. Web/model health OK,
workspace SHA совпадает с последним проверенным v42. Старые записи не переаттестованы.

Рекомендуемый порядок: typed trace и overflow → authoritative budgets → version/
policy/registry/lock → receipts и калибровка → короткий пилот → полный проход.
Для публикационной абляции дополнительно закрыть executor и statistical analysis.
