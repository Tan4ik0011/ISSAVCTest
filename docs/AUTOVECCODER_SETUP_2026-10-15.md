# AutoVecCoder-8B Q4_K_M в ISAC

Подключение от 15 октября 2026. Целевая машина: 32 ГБ ОЗУ, RTX 4060 Ti 8 ГБ.
Статус: **подключена и проверена через API ISAC и изолированный C++ runner**.

## Источники и расположение файлов

- Официальный checkpoint: [LiShangZ/AutoVecCoder-8B](https://huggingface.co/LiShangZ/AutoVecCoder-8B).
- Закреплённая ревизия: `59603ff611dd6201f3a084f889688d7253a932e2`.
- Исходные BF16-веса: `work/models/AutoVecCoder-8B-BF16/`.
- Файл сервера: `work/models/AutoVecCoder-8B-GGUF/AutoVecCoder-8B-Q4_K_M.gguf`.
- Размер Q4: `5027783552` байта; SHA-256:
  `d81058150d5d3883b9aeabdae6b0b4bc39d6bf79aa0eb5147cea0eeb528545b7`.
- Локальное окружение конвертации и журналы: `work/model-preparation/autoveccoder/`.
- Конвертер llama.cpp: commit `60081bb2b5b3294165a4d67c5cbeebe74c868014` (`b11046`).
- Образ сервера и quantizer:
  `ghcr.io/ggml-org/llama.cpp@sha256:131a7be5d90d6df75f32ffad405d71e354e9bdba806264b6a905339283925b85`.

Это конвертация официальных BF16-весов в GGUF с последующим Q4_K_M; повторного
квантования уже сжатых весов нет. Точность Q4 не считается равной BF16 по умолчанию.
Скачанные файлы и окружение исключены из Git. Старый Docker volume
`hpc-kernel-analyzer_llama-model-cache` с Qwen сохранён.

## Настройки приложения

Автоматически подключаемый [docker-compose.override.yml](../docker-compose.override.yml)
задаёт alias `autoveccoder-8b-q4` одновременно для llama-server и web.
GGUF монтируется в `/models` только для чтения.

- Контекст: 16384 токена, один слот, Flash Attention, K/V в q8_0.
- GPU layers: `auto`, fit включён с резервом 1024 MiB; минимальный контекст fit —
  16384. При занятой другими приложениями видеопамяти часть слоёв может остаться
  в ОЗУ. Реальное распределение следует смотреть в журнале загрузки.
- Thinking выключен через серверный `--reasoning off`, поддерживаемый авторским
  шаблоном. Устаревший дублирующий `--chat-template-kwargs` не используется.
  Это первоначальный режим интеграции, не заявление о режиме авторского benchmark.
- Максимум ответа: 6144 токена; timeout генерации: 600 с.
- Существующий профиль `qwen_thinking` задаёт sampling temperature=0.6,
  top_p=0.95, top_k=20, min_p=0, repeat_penalty=1. Сам профиль **не включает**
  reasoning. Первые три значения совпадают с авторским `generation_config.json`.

Интерфейс приложения: [localhost:8002](http://localhost:8002).
Модельный API: [localhost:8081/v1/models](http://localhost:8081/v1/models).
Веб-клиент использует прежний OpenAI-compatible Chat Completions API; изменения
Python-кода и численных правил для подключения не требуются.

## Повторная подготовка

Команды выполняются из корня ISAC. Сначала скачать pinned checkpoint через
`huggingface_hub.snapshot_download`, указав `repo_id`, `revision` из этого
документа и `local_dir=work/models/AutoVecCoder-8B-BF16`. Проверить размеры и
SHA-256 всех четырёх safetensors по
[метаданным pinned revision](https://huggingface.co/api/models/LiShangZ/AutoVecCoder-8B/revision/59603ff611dd6201f3a084f889688d7253a932e2?blobs=true).
Для подготовки исходного GGUF и Q4 требуется несколько десятков ГБ свободного
места. Конвертеру нужны его собственные pinned requirements, а не зависимости
pytest-окружения ISAC.

Получить исходники llama.cpp указанного commit и установить requirements
конвертера в отдельное окружение. Конверсия:

```powershell
& '.\work\model-preparation\autoveccoder\.venv\Scripts\python.exe' `
  'work/model-preparation/autoveccoder/llama-source/convert_hf_to_gguf.py' `
  'work/models/AutoVecCoder-8B-BF16' --outtype bf16 `
  --outfile 'work/models/AutoVecCoder-8B-GGUF/AutoVecCoder-8B-BF16.gguf' `
  --model-name 'AutoVecCoder-8B' --use-temp-file

docker run --rm --network none `
  -v "${PWD}/work/models/AutoVecCoder-8B-GGUF:/models" `
  --entrypoint /app/llama `
  ghcr.io/ggml-org/llama.cpp@sha256:131a7be5d90d6df75f32ffad405d71e354e9bdba806264b6a905339283925b85 `
  quantize /models/AutoVecCoder-8B-BF16.gguf `
  /models/AutoVecCoder-8B-Q4_K_M.gguf Q4_K_M
```

Запуск после проверки наличия GGUF:

```powershell
docker compose config --quiet
docker compose up -d --no-build llama-server web benchmark-runner
curl.exe --noproxy '*' --fail http://127.0.0.1:8081/health
curl.exe --noproxy '*' --fail http://127.0.0.1:8002/api/health
```

Сначала дождаться готовности llama-server. Запуск web восстанавливает его очередь
jobs, а запуск runner обрабатывает spool; перед изменением runtime проверить
отсутствие неожиданных queued/running jobs и файлов в inbox/working.

## Старые сессии и откат

Приостановленный frozen v43 не запускать с AutoVecCoder. Сервис генерации
использует глобальную модель и для старых сессий: перед возобновлением прежнего
исследования восстановить его Qwen3.5 runtime и закреплённые настройки.
Переключение модели не обнуляет историю, lifetime-бюджеты и резервы.

Исходный локальный override сохранён:
`work/model-preparation/autoveccoder/docker-compose.override.qwen35.before.yml`.
Для восстановления прежней конфигурации и сервисов:

```powershell
Copy-Item -LiteralPath `
  'work/model-preparation/autoveccoder/docker-compose.override.qwen35.before.yml' `
  -Destination 'docker-compose.override.yml'
docker compose config --quiet
docker compose up -d --no-build llama-server web benchmark-runner
```

## Проверка подключения

Проверена новая стандартная сессия с одним запросом и отдельным C++ исходником,
без TSVC-регистрации, auto/resume и сравнительного эксперимента:
[открыть результат](http://localhost:8002/?session=45dd7f4a092d40b09bf9ab50f022f881).

- `/v1/models` вернул `autoveccoder-8b-q4`; `/api/health` —
  `llm_available=true`. Фактический `n_ctx=16384`.
- Журнал загрузки подтвердил GPU offload `37/37` слоёв. CUDA model buffer:
  4455.34 MiB; CUDA KV buffer: 1224 MiB; CUDA compute buffer: 76.08 MiB.
  Это размеры отдельных буферов, не вся занятая видеопамять машины.
- Исходная функция прибавляла `1.0f` к элементам массива. AutoVecCoder вернула
  полный кандидат: 2350 input tokens, 312 output tokens, `finish_reason=stop`,
  reasoning отсутствует. Сохранённый код проверялся без ручной правки.
- Корректность: GCC ASan, GCC UBSan, GCC -O3, Clang -O3 прошли, расхождений 0.
- SIMD: `simd_transformation_decision.eligible=true`, область
  `changed_loop_code`. Исходник уже имел compiler SIMD; это проверка
  содержательного преобразования с SIMD, не нового пропуска компилятора.
- Сравнение моделей и подтверждение ускорения не проводились. В первом запросе
  сервер записал около 9.84 output tokens/s; это одиночное наблюдение при текущей
  нагрузке ПК, а не прогноз скорости всех задач ISAC.
- После удаления устаревшего дублирующего thinking-параметра сервер перезапущен;
  alias/context/health и короткий ответ C++ без thinking проверены повторно.
- SHA-256 документов всех **649** прежних сессий не изменились; добавлена только
  указанная проверочная сессия. Все 64 прежние команды TSVC остались `applied`,
  queued/running jobs отсутствуют. Пользовательская пауза v43 сохранена.

Доказательства и параметры находятся в `work/model-preparation/autoveccoder/`:
`INTEGRATION_MANIFEST.json`, `runtime-api.json`, `server-startup.log`,
`smoke-verified.json`, `verification-summary.json`, `smoke-candidate.cpp`.
Подготовка выполнялась отдельным Python-окружением; зависимости и исходники
Backend не менялись. Compose validation и live smoke прошли. Полный pytest/Ruff
для приложения не запускался: изменения ограничены конфигурацией и документацией.
