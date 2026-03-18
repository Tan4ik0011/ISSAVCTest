FROM python:3.10-slim-bookworm

# 1. Установка системных зависимостей
# build-essential — для g++
# clang-14 и libclang-14-dev — для clang++ и парсинга AST
RUN apt-get update && apt-get install -y \
    build-essential \
    clang-14 \
    libclang-14-dev \
    llvm-14 \
    && rm -rf /var/lib/apt/lists/*

# 2. Создание симлинков
# Чтобы Python мог найти библиотеку libclang.so, а BenchmarkEngine мог вызвать clang++
RUN ln -s /usr/bin/clang-14 /usr/bin/clang && \
    ln -s /usr/bin/clang++-14 /usr/bin/clang++ && \
    ln -sf /usr/lib/llvm-14/lib/libclang.so.1 /usr/lib/llvm-14/lib/libclang.so

WORKDIR /app

# 3. Установка Python-зависимостей
# Добавлен python-multipart (часто нужен для FastAPI)
COPY requirements.txt .
RUN pip install --no-cache-dir clang==14.0 fastapi uvicorn pydantic python-multipart

# 4. Копирование проекта
# Копируем всё, включая новые файлы (analyzer.py, optimizer.py, benchmarker.py и т.д.)
COPY . .

# 5. Настройка рабочей директории бэкенда
# Поскольку app.py теперь импортирует модули из текущей папки,
# мы должны запускаться именно из папки Backend
WORKDIR /app/Backend

# 6. Настройка окружения
# Указываем путь к библиотекам LLVM, чтобы clang-python их точно увидел
ENV LD_LIBRARY_PATH="/usr/lib/llvm-14/lib:$LD_LIBRARY_PATH"

EXPOSE 8000

# Запуск приложения
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]