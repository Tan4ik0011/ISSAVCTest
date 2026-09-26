# ISSAVCT: подключение, настройка и диагностика

ISSAVCT анализирует вычислительные циклы C/C++17, извлекает зависимости и
геометрию обращений к памяти, строит ограниченный SIMD-план, генерирует кандидата и
проверяет его корректность и производительность. LLM выбирает только разрешённую
стратегию; исполняемый C++ строят доверенные генераторы.

Основная документация проекта сведена к трём файлам, а генерируемый отчёт
PolyBench хранится рядом с его манифестом:

- этот файл — установка, подключение, конфигурация, архитектура и отладка;
- [TESTS_AND_EXAMPLES.md](TESTS_AND_EXAMPLES.md) — актуальные тесты, eval и примеры;
- [RESEARCH_DIRECTIONS.md](RESEARCH_DIRECTIONS.md) — научные направления,
  методика исследования и литература.
- [research/README.md](research/README.md) — родственные системы и альтернативные
  подходы к LLM-векторизации, супероптимизации и выбору преобразований.
- [eval/polybench/README.md](eval/polybench/README.md) — автоматически формируемая
  таблица planning portfolio PolyBench.

## 1. Базовое подключение через Docker Compose

### Требования

- Windows 10/11 с Docker Desktop и WSL 2 либо Linux с Docker Compose;
- порты `8000` для ISSAVCT и `8081` для локального LLM API;
- около 10 ГБ свободного места для образов и GGUF-модели;
- NVIDIA GPU и поддержка GPU в Docker для конфигурации по умолчанию.

Проверка окружения:

```bat
docker version
docker compose version
nvidia-smi
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

### Запуск из Windows CMD

Для видеокарты с 8 ГБ памяти начните с одного слота и контекста 8192:

```bat
cd /d D:\DIPLOM\ISAC
set LLAMA_CONTEXT_SIZE=8192
set LLAMA_PARALLEL=1
set LLAMA_GPU_LAYERS=99
set LLM_CANDIDATE_COUNT=1
set LLM_REPAIR_ATTEMPTS=0
docker compose up -d --build
```

### Запуск из PowerShell

```powershell
Set-Location D:\DIPLOM\ISAC
$env:LLAMA_CONTEXT_SIZE = "8192"
$env:LLAMA_PARALLEL = "1"
$env:LLAMA_GPU_LAYERS = "99"
$env:LLM_CANDIDATE_COUNT = "1"
$env:LLM_REPAIR_ATTEMPTS = "0"
docker compose up -d --build
```

### Запуск из WSL

```bash
cd /mnt/d/DIPLOM/ISAC
export LLAMA_CONTEXT_SIZE=8192
export LLAMA_PARALLEL=1
export LLAMA_GPU_LAYERS=99
export LLM_CANDIDATE_COUNT=1
export LLM_REPAIR_ATTEMPTS=0
docker compose up -d --build
```

Первый запуск скачивает модель. Готовность проверяется отдельно для каждого слоя:

```bat
docker compose ps
docker compose logs --tail=200 llama-server
curl http://localhost:8081/health
curl http://localhost:8081/v1/models
curl http://localhost:8000/api/health
```

Нормальный итог: модель загружена, `llama-server` слушает порт `8080` внутри
контейнера, `/api/health` сообщает о доступности анализатора и runner-а. Интерфейс:
<http://localhost:8000>, OpenAPI: <http://localhost:8000/api/docs>.

### CPU-режим без NVIDIA

```bat
set LLAMA_SERVER_IMAGE=ghcr.io/ggml-org/llama.cpp:server
set LLAMA_GPU_LAYERS=0
docker compose up -d --build
```

CPU-режим значительно медленнее. Для работы без LLM используйте mock/deterministic
eval из документа с тестами.

## 2. Сервисы и поток данных

| Сервис | Назначение |
|---|---|
| `spool-init` | создаёт очередь `/spool` и назначает права |
| `llama-server` | локальная Qwen2.5-Coder через OpenAI-совместимый API |
| `web` | интерфейс, FastAPI и статический анализ |
| `benchmark-runner` | компиляция, sanitizers, проверка результата и измерения |
| `cli` | одноразовые команды `python -m Backend.main` |

```text
браузер/API -> web -> libclang -> EvidencePack -> trusted plan
                     |                         |
                     |                         v
                     +-> spool volume -> benchmark-runner -> результат
                                      (без сети, read-only rootfs)
```

`web` не запускает пользовательский C++ непосредственно. Runner не имеет сети,
работает с read-only root filesystem, отдельным UID и лимитами CPU, памяти,
процессов, файлов и времени. Это усиление защиты, но не полноценная граница для
враждебной многопользовательской среды; для неё нужна отдельная VM, gVisor, Kata
Containers или специализированный sandbox.

## 3. Основные настройки

| Переменная | Назначение | Значение по умолчанию/рекомендация |
|---|---|---|
| `LLAMA_SERVER_IMAGE` | образ llama.cpp | CUDA-образ из Compose; CPU: `ghcr.io/ggml-org/llama.cpp:server` |
| `LLAMA_MODEL_REPO` | GGUF в Hugging Face | Qwen2.5-Coder-7B-Instruct Q4_K_M |
| `LLAMA_CONTEXT_SIZE` | контекст | `8192` для 8 ГБ VRAM |
| `LLAMA_PARALLEL` | параллельные слоты | `1` для 8 ГБ VRAM |
| `LLAMA_GPU_LAYERS` | слои на GPU | `99`; для CPU — `0` |
| `LLM_PROVIDER` | `llama_cpp`, `vllm`, `openai` | `llama_cpp` |
| `LLM_API_URL` | chat-completions endpoint | `http://llama-server:8080/v1/chat/completions` |
| `LLM_MODEL` | alias модели | `qwen2.5-coder-7b` |
| `LLM_TIMEOUT` | тайм-аут LLM, секунды | `300` |
| `LLM_MIN_SPEEDUP` | порог выбора кандидата | не ниже `1.0` |
| `LLM_MAX_BENCHMARK_CV` | максимум вариации | `0.10` |
| `LLM_MIN_BENCHMARK_SAMPLES` | минимум измерений | `15` |
| `BENCHMARK_SAMPLES` | базовая выборка runner-а | `15` |
| `BENCHMARK_ADAPTIVE_MAX_SAMPLES` | максимум адаптивной выборки | `31` |
| `ANALYSIS_TIMEOUT_SECONDS` | тайм-аут анализа | `300` |
| `ANALYSIS_CONCURRENCY` | число worker-процессов | `2` |
| `MAX_CODE_BYTES` | предел входного исходника | `100000`, максимум 1 МБ |

Для постоянной локальной конфигурации допустим `.env` рядом с
`docker-compose.yml`. Не коммитьте API-ключи и секреты.

Для внешнего vLLM:

```bat
set LLM_PROVIDER=vllm
set LLM_API_URL=http://host.docker.internal:8001/v1/chat/completions
set LLM_MODEL=your-model-alias
docker compose up -d web benchmark-runner spool-init
```

## 4. Анализ и API

Анализ примера через CLI-контейнер:

```bat
docker compose run --rm cli analyze examples/e02_daxpy.cpp -a -f
```

Произвольный файл можно открыть в веб-интерфейсе. Для CLI внутри запущенного
контейнера передайте файл в `/tmp` через stdin:

```bat
docker compose exec -T web sh -c "cat > /tmp/kernel.cpp" < kernel.cpp
docker compose exec -T web python -m Backend.main analyze /tmp/kernel.cpp --alignment-report --fact-report
```

Основные endpoint-ы:

- `GET /` — интерфейс;
- `GET /api/health` — состояние компонентов;
- `GET /api/docs` — Swagger UI;
- `POST /api/analyze` — статический анализ;
- `POST /api/benchmark` — задание изолированному runner-у.

Минимальный запрос:

```json
{
  "code": "void process(double* s, double* d, int w, int h) { for (int i=0; i<w*h; ++i) d[i]=2*s[i]; }",
  "annotate": true,
  "mode": "annotate",
  "levels": "1,2,3,4,5,6,7"
}
```

Веб-режим принимает самодостаточные ядра без пользовательских макросов и
произвольных `#include`. Локальный CLI рассчитан на доверенные файлы.

## 5. Локальный запуск Python

Требуются Python 3.11 и libclang 14.

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
uvicorn Backend.app:app --host 127.0.0.1 --port 8000
```

Для разработки:

```bat
python -m pip install -r requirements-dev.txt
```

Если используется системный LLVM:

```bat
set LIBCLANG_FILE=C:\Program Files\LLVM\bin\libclang.dll
```

Без Docker `BENCHMARK_MODE=disabled`, поэтому `/api/benchmark` возвращает HTTP 503.
Локальный бенчмарк разрешён только для доверенного кода:

```bat
python -m Backend.main benchmark original.cpp candidate.cpp --unsafe-local
```

## 6. Диагностика от внешнего контура к внутреннему

### Docker daemon

```bat
docker info
docker context show
docker compose config
```

`open //./pipe/dockerDesktopLinuxEngine: Access is denied` означает, что Docker
Desktop не запущен, выбран неверный context или текущему пользователю недоступен
Docker engine.

### Состояние контейнеров

```bat
docker compose ps -a
docker compose logs --tail=200 spool-init
docker compose logs --tail=200 web
docker compose logs --tail=200 benchmark-runner
docker compose logs --tail=200 llama-server
```

Для непрерывного просмотра добавьте `-f`. Сначала должен успешно завершиться
`spool-init`, затем запускаются `web` и `benchmark-runner`.

### Сеть и health checks

```bat
curl -v http://localhost:8000/api/health
curl -v http://localhost:8081/health
docker compose exec web python -c "import urllib.request; print(urllib.request.urlopen('http://llama-server:8080/health').read())"
```

Если внешний `8081` отвечает, а запрос из `web` нет, проверьте имя сервиса,
compose-сеть и `LLM_API_URL`. Если наоборот — порт занят на хосте или заблокирован
firewall.

### GPU и память модели

```bat
docker compose logs --tail=300 llama-server
docker compose exec llama-server nvidia-smi
```

При `CUDA out of memory` уменьшайте параметры в порядке:

1. `LLAMA_PARALLEL=1`;
2. `LLAMA_CONTEXT_SIZE=8192`, затем `4096`;
3. уменьшите `LLAMA_GPU_LAYERS`;
4. перейдите на меньшую квантизацию или CPU-образ.

`health: starting` во время первого запуска обычно означает загрузку модели. Ищите
в логах `model loaded` и `listening`.

### libclang

```bat
python -c "import clang.cindex; print(clang.cindex.Config.library_path, clang.cindex.Config.library_file)"
python -m Backend.main analyze examples/e01_copy.cpp
```

Ошибки `LibclangError` или несовпадение символов DLL обычно означают конфликт
Python bindings и нативной библиотеки. Используйте Python 3.11 и версии из
`requirements.txt`; в контейнере ожидается LLVM 14.

### Очередь и runner

```bat
docker compose exec web sh -c "id; ls -ld /spool /spool/inbox /spool/working /spool/results"
docker compose exec benchmark-runner sh -c "id; ls -ld /spool /spool/inbox /spool/working /spool/results"
docker compose logs --tail=300 benchmark-runner
```

`missing_runner`, тайм-аут или зависшие задания требуют проверки прав volume,
состояния runner-а и лимитов. Сначала перезапустите только runner:

```bat
docker compose restart benchmark-runner
```

### Статусы LLM и verifier

| Статус/симптом | Значение и действие |
|---|---|
| `invalid_response` | ответ модели не прошёл JSON Schema; проверьте endpoint и логи `web` |
| `model_unsupported` | модель отказалась выбрать разрешённую стратегию |
| `missing_proof` | недостаточно доказательств диапазона, aliasing или выравнивания |
| `policy_rejected` | доказано ограничение безопасности, например recurrence |
| `unsupported_pattern` | trusted-генератор для формы ещё не реализован |
| `verification_failed` | смотрите этап: parse, compile, sanitizer, boundary, matrix или mismatch |
| `verified_no_gain` | код корректен, но ускорение статистически не подтверждено |
| `compiler_specific_gain` | выигрыш подтверждён только одним компилятором |
| `selected_accelerating` | корректность и ускорение подтверждены обоими компиляторами |

### Сборочный кэш

```bat
docker compose build --progress=plain web benchmark-runner
docker compose images
docker image ls
docker system df
```

Для диагностики без кэша:

```bat
docker compose build --no-cache --progress=plain web benchmark-runner
```

Не используйте `--no-cache` как постоянное решение: сначала найдите слой, который
не инвалидируется ожидаемым образом.

### Порты Windows

```powershell
Get-NetTCPConnection -LocalPort 8000,8081 -ErrorAction SilentlyContinue
```

Если порт занят, остановите конфликтующий процесс либо измените host-port в
`docker-compose.yml`.

## 7. Остановка и очистка

```bat
docker compose down
docker compose up -d --force-recreate
```

Удалить очередь и model cache:

```bat
docker compose down -v
```

Последняя команда требует повторной загрузки модели. Не подключайте каталоги хоста
и секреты к `benchmark-runner`; не переносите компилятор в процесс `web`.

## 8. Технические границы

- основной анализ рассчитан на обычные `for`-циклы;
- анализ aliasing и аффинных диапазонов консервативен;
- floating-point reduction может менять порядок операций;
- ускорение зависит от CPU, компилятора, размеров и фоновой нагрузки;
- система не выполняет автоматический merge кандидата;
- обучение модели и произвольная генерация C++ не входят в доверенный контур.
