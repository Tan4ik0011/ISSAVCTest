from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _read_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


def _read_float(name: str, default: float, *, minimum: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    max_code_bytes: int = 100_000
    analysis_timeout_seconds: int = 15
    analysis_concurrency: int = 2
    isolate_analysis: bool = True
    benchmark_mode: str = "disabled"
    benchmark_spool_dir: Path = Path("/spool")
    benchmark_timeout_seconds: int = 120
    cors_origins: tuple[str, ...] = ()
    llm_enabled: bool = False
    llm_api_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "qwen2.5-coder-7b"
    llm_provider: str = "llama_cpp"
    llm_candidate_count: int = 1
    llm_repair_attempts: int = 0
    llm_min_speedup: float = 1.0
    llm_max_benchmark_cv: float = 0.10
    llm_min_benchmark_samples: int = 15

    @classmethod
    def from_env(cls) -> "Settings":
        origins = tuple(
            item.strip()
            for item in os.getenv("CORS_ORIGINS", "").split(",")
            if item.strip()
        )
        mode = os.getenv("BENCHMARK_MODE", "disabled").strip().lower()
        if mode not in {"disabled", "spool"}:
            raise ValueError("BENCHMARK_MODE must be disabled or spool")
        llm_provider = os.getenv("LLM_PROVIDER", "llama_cpp").strip().lower()
        if llm_provider not in {"llama_cpp", "vllm", "openai"}:
            raise ValueError("LLM_PROVIDER must be llama_cpp, vllm or openai")

        return cls(
            max_code_bytes=_read_int(
                "MAX_CODE_BYTES", 100_000, minimum=1_000, maximum=1_000_000
            ),
            analysis_timeout_seconds=_read_int(
                "ANALYSIS_TIMEOUT_SECONDS", 15, minimum=2, maximum=300
            ),
            analysis_concurrency=_read_int(
                "ANALYSIS_CONCURRENCY", 2, minimum=1, maximum=8
            ),
            isolate_analysis=_read_bool("ISOLATE_ANALYSIS", True),
            benchmark_mode=mode,
            benchmark_spool_dir=Path(os.getenv("BENCHMARK_SPOOL_DIR", "/spool")),
            benchmark_timeout_seconds=_read_int(
                "BENCHMARK_TIMEOUT_SECONDS", 120, minimum=5, maximum=600
            ),
            cors_origins=origins,
            llm_enabled=_read_bool("LLM_ENABLED", False),
            llm_api_url=os.getenv("LLM_API_URL", ""),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_model=os.getenv("LLM_MODEL", "qwen2.5-coder-7b"),
            llm_provider=llm_provider,
            llm_candidate_count=_read_int(
                "LLM_CANDIDATE_COUNT", 1, minimum=1, maximum=5
            ),
            llm_repair_attempts=_read_int(
                "LLM_REPAIR_ATTEMPTS", 0, minimum=0, maximum=2
            ),
            llm_min_speedup=_read_float("LLM_MIN_SPEEDUP", 1.0, minimum=0.0),
            llm_max_benchmark_cv=_read_float(
                "LLM_MAX_BENCHMARK_CV", 0.10, minimum=0.0
            ),
            llm_min_benchmark_samples=_read_int(
                "LLM_MIN_BENCHMARK_SAMPLES", 15, minimum=9, maximum=51
            ),
        )
