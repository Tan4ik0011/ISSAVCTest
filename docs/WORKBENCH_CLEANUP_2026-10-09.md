# Очистка под генерацию кода Qwen — 9 октября 2026

Checkpoint до изменений: `ad7cd45`. Новый цикл генерации реализован; полный план:
[QWEN_CODE_GENERATION_PLAN.md](QWEN_CODE_GENERATION_PLAN.md).

## Удалено

- Неиспользуемая `Backend/ontology/__init__.py`.
- Дублирующий `verification/data_flow_compare.py`; пакет и тесты используют
  существующий `dfg_compare.py`. Его описание уточнено: сравнение — диагностика,
  а не доказательство эквивалентности C++.
- `_historical_leading_vectors_job` и импорты только исторического стенда.
- Неиспользуемый `_extract_code`, отключённый model-repair механизм и тесты
  удалённых функций. Новый repair работает через отдельный session worker.
- Пустые compatibility-параметры `strategies`/`use_new_pipeline` анализатора.
- Неиспользуемые настройки LLM_CANDIDATE_COUNT/LLM_REPAIR_ATTEMPTS/LLM_ALL_ISSUES.
- Web-маршруты transform, checked-transform, numeric-portfolio, fixed-element,
  patterns/discover, patterns/apply, leading-vectors, analyze-benchmark.
- Старые UI-кнопки шаблонов/AST-transform и выбор двух trusted-plan LLM-режимов.
- API-тесты только удалённых портфельных маршрутов; добавлена проверка их 404.
- Из продуктовых рекомендаций исключены parallel for, call-graph summaries,
  необоснованные alignment annotations/assume_aligned, alignment score и ivdep.

## Сохранено и почему

- AST, зависимости, геометрия, статические рекомендации: будущий вход Qwen.
- EvidencePack, метрики Егунова, отчёты компиляторов: данные и оценка кандидатов.
- Queue/runner, verifier, harness и статистика: проверка модельного кода.
- N1/N4/МВВ, trusted-plan evaluator, AST-transformer, eval и исследовательские
  корпуса: контрольные реализации для воспроизводимого сравнения и тесты.
  Они не вызываются новым web-анализом и не заменяют будущую генерацию Qwen.
- Frozen-снимки, лицензии и raw work-артефакты не изменялись.

## Новый продуктовый контур

UI принимает исходник и показывает метрики/память/рекомендации. Qwen возвращает
полную изменённую функцию. SQLite хранит исходник, точные prompts, ответы,
ревизии, diff, проверки и события до 20 запросов. Пошаговый режим требует
разрешения на запуск; доступны ручные правки, автоматический поиск, пауза,
остановка, восстановление истории и экспорт.
Редактирование сбрасывает предыдущую квалификацию; запоздалый ответ старого
задания не применяется. Скачивание непроверенного кода явно именуется unverified.

Capabilities показывает `qwen_code_generation`, `status=implemented`,
`available=true`, `max_attempts=20`, `default_review_mode=step`.
Web принимает только static levels 1,2,5,6,7 и mode=annotate, поэтому старый
генератор шаблонов не запускается скрыто при снятии метрик.

## Проверка

- Финальный прогон session/API/scope/benchmarker/matrix/stats/strategies/LLM/
  analyzer/main: **249 passed, 1 skipped**. Единственный пропуск требует Linux.
- Отдельный изолированный Linux-прогон: **3 native-теста passed**.
  Пустая копия и пропуск блоков отклонены; корректный masked AVX2 принят.
- Исправлена потеря leading dimension у b[k*N+j]; соответствующая регрессия проходит.
- Новый typed AST-счётчик исключает заголовок цикла: copy=0, DAXPY=2;
  ветви/вложенные циклы/вызовы получают неизвестную стоимость.
- Исправлен существенный дефект старого стенда: одинаковые данные разных
  буферов маскировали пропуск записей. Теперь seeds различаются, сравнивается
  всё backing storage, добавлены размеры 31/32/33/65/257 и смещения SIMD.
- Node `--check` и `git diff --check` проходят.
- Docker web/runner обновлены; UI проверен в браузере на localhost:8000.
  Qwen2.5-Coder-7B Q4_K_M работает с контекстом 16384, одним слотом,
  batch=512/ubatch=128, Flash Attention на RTX 4060 Ti 8 GB.
- Реальный Qwen ответ для e01_copy прошёл GCC/Clang/ASan/UBSan без ручных правок
  с первой попытки. Общий выигрыш скорости не подтверждён.
- e06_blend_branch прошёл на пятой попытке с подсказками в prompt, без ручной
  правки C++; SIMD подтверждён, общий выигрыш GCC/Clang не подтверждён.
- МВВ проверен отдельно специализированным offline-стендом; матричная сигнатура
  в новом Qwen workflow пока получает requires_harness.

Полные результаты текущего прогона: `work/qwen-generation-20261009/`.

Дополнение: `generated_matrix.py` поддерживает exact FP row/column-major
dot/update для double/float. Старые сессии без попыток можно reanalyze;
кандидаты можно перепроверить с архивированием прежней квалификации.
Финальный прогон после матричного адаптера: 258 passed, 1 skipped; 10 native passed.
Alias-тесты используют 2W-1 строк, чтобы действительно запускать SIMD.
Попытка Qwen 3 для column-major отклонена из-за пересечения matrix/vector;
прежнее ошибочное подтверждение снято. Отчёт: `work/matrix-generation-20261009/README.md`.
Локальный venv использовал PyYAML из существующего Python installation;
native-тесты выполнялись в Linux-контейнере с read-only исходниками и без сети.
