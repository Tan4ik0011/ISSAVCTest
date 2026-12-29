# Запуск продолжения TSVC151 v43

14 октября 2026, 22:12 МСК. По запросу пользователя полный tolerance поиск
возобновлён в фоне. Это продолжение существующей истории по 151 функции,
с общим lifetime-пределом 100 попыток на функцию, включая другие режимы и controls.

## Закреплённая версия

- Implementation SHA256: `1221132f0877f7004207fb5a5583a05c5fad82fb5bc52c34779d2903269faceb`.
- Transition SHA256: `15089b461af31de1e7d73b1387afb32ea17d861dc4fda262cbc4898ffce1f7b0`.
- Protocol: `qwen-numerical-tolerance-review-v41-continuation-v43`.
- Метод: `contract_family_routes_v1`, `public_cost_ucb`; новые попытки выбирают
  семейство преобразования и маршрут обычного C++ либо явного SIMD.
- Манифест: `work/tsvc151-20261011/launch-v43/transition.json`.
  Там закреплены исходники, controller hashes, предыдущая история и границы
  первой новой попытки. `source/` и `history/` сохранены отдельно.

Локальная Qwen3.5-9B Q4_K_M работает на RTX4060Ti 8GB через llama.cpp.
GGUF SHA256 `03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8`;
build `b11046-60081bb2b`; context16384, output6144, reasoning budget4096.
Output ceiling уменьшен с8192, чтобы сохранить полный исходник/контракт/контрпример
и достаточное место для входа. Все104 текущих подготовленных открытых prompts
прошли actual chat-template/tokenizer preflight, максимум8553 input tokens.
Для новых и будущих repair prompts preflight выполняется перед расходом попытки.
Полная конфигурация: `launch-v43/runtime-provenance.json`.

## Исправленные блокеры

Типизированные float→integer conversions больше не исчезают из structural trace.
Промежуточное signed overflow проверяется до affine simplification, включая
scalar/unroll/tail/SIMD pointer expressions. Неподдержанные интегральные locals
консервативно требуют ревью.

Dashboard и offline allocator читают действительные lifetime costs/reservations;
утраченная/неизвестная история и незарегистрированные TSVC SID запрещают генерацию.
До границы учтено753 lifetime requests и215 unused control reservations у10 функций.
В число215 включён ещё незакрытый review s122; принятый fixed SIMD control с
необязательной второй speed series не резервирует попытки и не объявляется ускорением.
Исправленный сравнительный offline plan содержит146 eligible functions/292 units,
пять исключений по его критериям. Он **не исполняется** этим controller;
основной поиск сохраняет все151 функции. Прежний ошибочный plan сохранён в history.

OS process lock исключает второго writer и освобождается после смерти процесса.
Глобальные pause/mode применяются перед первым обходом. Старые попытки/курсор/
session IDs/caps/carried requests сохранены;113 существующих tolerance sessions
получили явную границу политики, новые sessions получают её до первой генерации.

Новые speed endpoints требуют разных native job IDs, actual runner implementation
SHA, source/candidate/numerical-contract SHA и неизменённых native results.
Receipts сохраняются до очистки spool. Discovery/confirmation используют
отдельные order phases1/0 при одинаковых входах; timer protocol
`restored_original_global_arrays_v5`. Старое принятие не заменяет новую квалификацию.
Шесть исторических tolerance ускорений сохранены закрытыми и отмечены historical;
они не приписываются новой версии. Смешанные control comparisons не получают
совокупных inferential p-values/CI.

## Проверки и фактический запуск

- Structural Linux harness:82 passed, без пропусков;18 новых negative regressions.
- Main/controller/budget integration:90 passed; дополнительные focused checks26 passed.
- Native measurement/flags/replay/receipts Linux harness:35 passed, без пропусков.
- Новый/переработанный budget/receipt/transition/prompt modules и новые tests:
  Ruff clean с явным исключениемN999 для прежнего имени Backend.
  Старые style findings остальных модулей не объявляются исправленными.
- Compose и health проходят; host/web/runner implementation hashes совпадают.
- Frozen A/A через deployed queue/runner: same-source va, GCC+Clang, обе фазы.
  Все проверки корректности пройдены; speedup0.9968–1.010207, CV0.0357–0.0650,
  31sample в каждой серии; все lower CI<1, ложного gain нет.
  Это ограниченная калибровка, не оценка population false-positive rate.
  Артефакт: `launch-v43/aa-calibration-frozen.json`.

Writer PID106876, launcher46148. Command61 resume применён; heartbeat свежий,
mode=tolerance, paused=false, phase_errors пусты. Первый новый случай s352
успешно прошёл baseline; Qwen генерирует attempt1 с prefix_peeling/source_refactor.
У него lifetime_spent3 (две прежние попытки другого режима плюс новая), remaining97.
Во время генерации наблюдалась GPU загрузка97%, VRAM7750MiB.

Фоновый monitor `tsvc` возобновлён с новой SHA/границей. Он сообщает о завершении
или новом actionable failure, выполняет ограниченные reviews через review_watch
и сохраняет итог отдельно в `TOLERANCE_FULL_RESULT_CONTINUATION_V43.md`.
Покрытие151/151 само по себе не завершает поиск; pending review/qualification/
confirmation, active jobs и unused reservations не являются успешным закрытием.

Новых подтверждённых ускорений на момент запуска ещё нет. Сравнительный executor,
статистическая мощность и независимый transfer corpus остаются отдельной работой
для публикации; текущий запуск не является151 свежим независимым экспериментом.

## Операционная коррекция 14 октября, 23:20 МСК

Контрольный runtime guard обнаружил устаревшие зеркала8192 output tokens.
Они исправлены на фактически закреплённые в манифесте и модели6144 под OS lock,
после административной pause и проверки нулевых активных jobs. Исходные JSON,
before/after SHA и полный перечень проверок сохранены в
`launch-v43/runtime-erratum/`. Протокол, реализация, история, бюджеты и фактические
настройки модели не менялись. Writer теперь41068; свежий heartbeat, pause снята,
строгие guard equalities проверены. Единичный timeout s424 сохранён как потраченная
попытка; поиск не сбрасывался.
