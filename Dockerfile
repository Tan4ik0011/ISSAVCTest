FROM python:3.11-slim-bookworm AS analysis-deps

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LIBCLANG_FILE=/usr/lib/llvm-14/lib/libclang.so.1

RUN apt-get update \
    && apt-get install -y --no-install-recommends libclang-14-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt


FROM analysis-deps AS toolchain-deps

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential clang-14 libclang-rt-14-dev \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/clang++-14 /usr/local/bin/clang++


# Keep source copies after dependency layers. Python and UI edits then reuse
# the expensive libclang/compiler layers on the next Docker rebuild.  The CLI
# also needs GCC/Clang because SIMD EvidencePacks include their vectorization
# remarks.
FROM toolchain-deps AS analysis-base

COPY Backend ./Backend
COPY eval ./eval
COPY index.html README.md pyproject.toml ./


FROM toolchain-deps AS web

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/app app \
    && chown -R app:app /app /home/app

COPY --chown=10001:10001 Backend ./Backend
COPY --chown=10001:10001 eval ./eval
COPY --chown=10001:10001 index.html README.md pyproject.toml ./

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"]
CMD ["uvicorn", "Backend.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]


FROM toolchain-deps AS runner

RUN groupadd --gid 10001 app \
    && groupadd --gid 10002 sandbox \
    && useradd --uid 10002 --gid 10002 --no-create-home --shell /usr/sbin/nologin sandbox \
    && usermod --append --groups app root

COPY Backend ./Backend
COPY eval ./eval
COPY index.html README.md pyproject.toml ./

ENV BENCHMARK_SPOOL_DIR=/spool \
    BENCHMARK_SANDBOX_UID=10002 \
    BENCHMARK_SANDBOX_GID=10002 \
    BENCHMARK_RESULT_UID=10001 \
    BENCHMARK_RESULT_GID=10001

USER root
CMD ["python", "-m", "Backend.runner"]


FROM runner AS verification

RUN pip install --no-cache-dir pytest==9.1.1
