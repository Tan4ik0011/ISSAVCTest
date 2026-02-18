FROM python:3.10-slim-bookworm

RUN apt-get update && apt-get install -y \
    build-essential \
    clang-14 \
    libclang-14-dev \
    && rm -rf /var/lib/apt/lists/*

RUN ln -sf /usr/lib/llvm-14/lib/libclang.so.1 /usr/lib/llvm-14/lib/libclang.so

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir clang==14.0 fastapi uvicorn pydantic

COPY . .

WORKDIR /app/Backend

EXPOSE 8000

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]