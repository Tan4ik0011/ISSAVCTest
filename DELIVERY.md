# Запуск готовой сборки ISAC
Ветка delivery/ghcr публикует два образа GHCR с полным хешем коммита.
Для запуска нужны Docker Compose и локальная Ollama с моделью.
В PowerShell из каталога этой ветки:
```powershell
ollama pull qwen2.5-coder:7b
$env:ISAC_TAG = git rev-parse HEAD
docker compose -f compose.delivery.yml pull
docker compose -f compose.delivery.yml up -d
```
Открыть http://localhost:8000. Для другой установленной модели задайте LLM_MODEL.
Из контейнера Ollama должна быть доступна через host.docker.internal:11434.
Если используется другой адрес, задайте LLM_API_URL с путём /v1/chat/completions.
