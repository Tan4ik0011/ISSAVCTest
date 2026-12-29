# Ограниченный AutoVecCoder TSVC2 pilot, 16 октября 2026

Протокол `autoveccoder-tsvc2-strict-20261016-v1` закрепляет 12 функций и максимум
3 новых запроса к модели на каждую, всего 36. Четыре исторических strict-positive
controls: `s276`, `s271`, `s442`, `s2275`. Восемь возможностей, отобранных по
исходному коду: `s292`, `s116`, `s212`, `s315`, `s221`, `s222`, `s341`, `s342`.
Это целевой pilot с известной историей функций, не независимая тестовая выборка.

Общий lifetime-предел 100 запросов на функцию, прежние попытки и reservations
controls сохраняются. Серверное `query_budget` остаётся источником решения о
доступном бюджете. Неизвестный ответ на POST сохраняет исходный idempotency key;
возобновление не создаёт заменяющий запрос. Контроллер делает по одному посещению
функции за обход, сохраняет состояние и завершает ограниченный запуск.

Модель `autoveccoder-8b-q4`, GGUF SHA-256
`d81058150d5d3883b9aeabdae6b0b4bc39d6bf79aa0eb5147cea0eeb528545b7`;
context 16384, output ceiling 6144, reasoning выключен. Параметры протокола:
temperature 0.6, top-p 0.95, top-k 20, min-p 0, repeat penalty 1,
seed `1001 + attempt - 1`. Source-specific notes в протоколе служат метаданными
отбора/ревью и не передаются модели: evidence profile `code_counterexample`
не допускает custom note. Используются полные неизменённые catalog sources,
`direct_simd`, `tsvc151_v1`, strict/exact и цель `simd_transformation`.

Каждая возвращённая revision проходит production native verification.
Для подходящего содержательного SIMD-кандидата далее последовательно выполняются
существующие изолированные `public_special_gate` (44 сценария × 4 конфигурации)
и закрытая `qualify` (256 × 4). Исходники Backend/eval/work монтируются read-only,
запись разрешена только в новую папку controller. Проверяются source/candidate
SHA; C++17, точный FP, запрет FMA/fast-math, зависимости, aliasing и границы
остаются под существующими правилами harness.

Провал закрытой qualification завершает функцию: ни её входы, ни выходы,
ни подсказка для повторной генерации не отправляются API модели. Принятие требует
structural certificate существующего auditor либо независимого ревью.
`needs_review` сохраняется как pending, без фиктивного принятия и новых попыток.
После принятия корректности и содержательного SIMD поиск по функции прекращается.
Native timing сохраняется только как предварительное наблюдение: pilot не
выдаёт v43-квалификацию ускорения и не объявляет формальных confirmed accelerations.

Артефакты находятся в `work/autoveccoder-tsvc2-20261016/`:
`protocol.json`, SHA-bound `launch-manifest.json`, `controller-state.json`,
`controller-health.json`, `controller-report.json`, `controller-sessions/`,
`controller-gates/`. Controller может зеркалировать только новый дочерний
`work/tsvc151-20261011/autovec-20261016/run-state.json`.
Он не возобновляет старый Qwen study и не пишет его lock/control/state.
Собственные файлы `PAUSE`/`STOP` и флаги сессии останавливают новые действия.

Проверка без POST и без изменения state:

```powershell
& '.\tools\ecc-checks\.venv\Scripts\python.exe' -B -u -m work.autoveccoder-tsvc2-20261016.controller --validate
```

Запуск требует `--run` и корректного `launch-manifest.json`, связывающего SHA
протокола, controller, реализации verifier и обоих qualification tools. Параметр
`--max-visits` ограничивает одно исполнение диапазоном 1–36; lifetime-учёт и ledger
сохраняются между исполнениями. Перед каждым POST повторно проверяются runtime,
alias модели, context/output limits, strict session identity и shared budget.

Подготовка controller проверена offline: **17 pytest passed**, Ruff clean с
отдельным исключением `N999` для существующего имени `Backend`.
Тесты охватывают reservations, предел трёх запросов, последний native verify после
исчерпания model budget, resume/idempotency, pause, закрытый no-leak endpoint,
pending review и отказ при drift протокола/runtime/source/numerical policy.
Основной агент подтвердил GET-only `--validate` на 12 готовых source baselines;
на этой границе запросов к модели было 0. Эти проверки controller не являются
результатами генерации, доказательством SIMD или измерением ускорения.

Фактический запуск начался 16 октября в 03:12 МСК. Первый ответ `s276`
содержал пояснения перед C++ и получил `invalid_response`; 3668 output tokens,
79.48 секунды, без принятой revision. Эта попытка остаётся в бюджете.
Контроллер остановился на Windows sharing lock при атомарной записи нового
дочернего state. Добавлены ограниченные повторы записи; **20 pytest passed**,
Ruff clean с тем же отдельным исключением `N999`. Исходный manifest и ошибка
сохранены в `*.initial*`, исправление связано с manifest revision 2.

В 03:15 МСК тот же прогон возобновлён; protocol SHA и лимиты сохранены.
Проверка после запуска подтвердила работающий controller, вторую генерацию
`s276`, отсутствие текущей ошибки и сохранность всех 650 прежних session docs,
64 команд и резервов controls. Старый study остаётся paused.
Живое состояние: `controller-health.json` и `controller-state.json`;
`controller-report.json` обновляется при завершении controller invocation.
