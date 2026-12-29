from __future__ import annotations

import tempfile
import time
import multiprocessing
import logging
import os
import re
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .analyzer import AnalyzerConfigurationError, AnalyzerEngine, CppParseError
from .benchmark_queue import BenchmarkQueueClient, BenchmarkQueueError
from .config import Settings
from .models import NullRepository
from .analyzer import _parse_levels
from .transformer.engine import ASTTransformerEngine, TransformResult


PROJECT_ROOT = Path(__file__).resolve().parents[1]
INDEX_FILE = PROJECT_ROOT / "index.html"
logger = logging.getLogger(__name__)


ANALYSIS_MODULES: tuple[dict[str, object], ...] = (
    {
        "id": 1,
        "name": "Статические правила и pragma",
        "description": "Правила безопасности, зависимостей, SIMD, OpenMP и редукций.",
        "group": "static",
        "default_enabled": True,
    },
    {
        "id": 2,
        "name": "Отчёты компилятора",
        "description": "Диагностика успешной и пропущенной автовекторизации.",
        "group": "static",
        "default_enabled": True,
    },
    {
        "id": 3,
        "name": "AVX2 intrinsics через LLM",
        "description": "Генерация и проверка SIMD-кандидата на AVX2.",
        "group": "generation",
        "default_enabled": False,
        "requires": "llm",
    },
    {
        "id": 4,
        "name": "Переносимый SIMD через LLM",
        "description": "Генерация кандидата на переносимых SIMD-шаблонах.",
        "group": "generation",
        "default_enabled": False,
        "requires": "llm",
    },
    {
        "id": 5,
        "name": "Loop/cache-диагностика",
        "description": "Tiling, interchange, strip-mining и оценка рабочего набора тайла.",
        "group": "static",
        "default_enabled": True,
    },
    {
        "id": 6,
        "name": "Статические метрики",
        "description": "Bytes/FLOPs на итерацию, типы доступа и давление на регистры.",
        "group": "insights",
        "default_enabled": True,
    },
    {
        "id": 7,
        "name": "Память и alignment",
        "description": "Индексы, области памяти, leading dimension и выравнивание.",
        "group": "insights",
        "default_enabled": True,
    },
)

ANALYSIS_MODULE_GROUPS: tuple[dict[str, str], ...] = (
    {"id": "static", "name": "Статический анализ"},
    {"id": "generation", "name": "Генерация кандидатов"},
    {"id": "insights", "name": "Метрики и память"},
)

AST_TRANSFORMATIONS: tuple[dict[str, object], ...] = (
    {
        "id": "interchange",
        "name": "Loop interchange",
        "description": "Меняет местами циклы идеального 2D/3D-гнезда.",
        "parameters": [],
        "recommended_by": ["LOOP_INTER01"],
    },
    {
        "id": "strip_mine",
        "name": "Strip-mining",
        "description": "Разбивает одномерный цикл на блоки фиксированного размера.",
        "parameters": ["strip_mine_factor"],
        "recommended_by": ["LOOP_STR01", "LOOP_STR02"],
        "suppressed_by": ["RPT03"],
    },
    {
        "id": "peel",
        "name": "Peeling",
        "description": "Выносит первые итерации перед основным циклом.",
        "parameters": ["peel_count"],
        "recommended_by": ["LOOP_STR02"],
    },
    {
        "id": "tile",
        "name": "2D tiling",
        "description": "Разбивает идеальное двумерное гнездо на тайлы.",
        "parameters": ["tile_size"],
        "recommended_by": ["LOOP_CACHE01"],
    },
    {
        "id": "hoist",
        "name": "Invariant hoisting",
        "description": "Выносит инвариантную адресную арифметику из внутреннего цикла.",
        "parameters": [],
        "recommended_by": [],
    },
    {
        "id": "fusion",
        "name": "Loop fusion",
        "description": "Сливает совместимые соседние циклы.",
        "parameters": [],
        "recommended_by": [],
    },
    {
        "id": "fission",
        "name": "Loop fission",
        "description": "Разделяет независимые части тела цикла.",
        "parameters": [],
        "recommended_by": [],
    },
    {
        "id": "vl_strip",
        "name": "Vector-length strip-mining",
        "description": "Выбирает размер блока по типу данных и SIMD-архитектуре.",
        "parameters": ["simd_bits", "arch"],
        "recommended_by": ["LOOP_STR01"],
        "suppressed_by": ["RPT03"],
    },
)


def _llm_is_available(settings: Settings) -> bool:
    if not settings.llm_enabled:
        return False
    try:
        from .llm_engine import get_llm_engine

        return get_llm_engine().is_available()
    except Exception:
        return False


def _analysis_capabilities(
    settings: Settings, *, llm_available: bool | None = None
) -> dict[str, object]:
    if llm_available is None:
        llm_available = _llm_is_available(settings)

    modules: list[dict[str, object]] = []
    for definition in ANALYSIS_MODULES:
        module = dict(definition)
        requirement = module.pop("requires", None)
        available = requirement != "llm" or llm_available
        module["available"] = available
        module["reason"] = (
            "LLM отключена или модель недоступна" if requirement == "llm" and not available else ""
        )
        modules.append(module)

    return {
        "schema_version": 1,
        "groups": [dict(group) for group in ANALYSIS_MODULE_GROUPS],
        "modules": modules,
        "transformations": [dict(item) for item in AST_TRANSFORMATIONS],
    }


def _transform_result_to_dict(result: TransformResult) -> dict[str, object]:
    verification_performed = (
        result.has_changes
        and result.ast_equivalent is not None
        and result.dfg_equivalent is not None
    )
    verification_passed = (
        verification_performed
        and result.ast_equivalent is True
        and result.dfg_equivalent is True
    )
    return {
        "success": result.success,
        "has_changes": result.has_changes,
        "transformed_code": result.transformed_code,
        "diff": result.diff,
        "changes": [asdict(item) for item in result.diffs],
        "warnings": list(result.warnings),
        "error": result.error,
        "verification": {
            "performed": verification_performed,
            "passed": verification_passed,
            "ast_equivalent": result.ast_equivalent,
            "dfg_equivalent": result.dfg_equivalent,
            "similarity": result.similarity,
        },
    }


class AnalysisProcessError(RuntimeError):
    pass


def _analysis_worker(
    source_path: str, annotate: bool, mode: str, levels: set[int], connection, timeout: int
) -> None:
    try:
        if os.name == "posix":
            import resource

            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout + 1))
            memory_limit = 768 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
        result = AnalyzerEngine(NullRepository(), levels=levels).analyze(
            source_path, annotate=annotate, mode=mode
        )
        connection.send({"kind": "ok", "result": result.to_dict()})
    except CppParseError as exc:
        connection.send(
            {
                "kind": "parse",
                "diagnostics": [asdict(item) for item in exc.diagnostics],
            }
        )
    except AnalyzerConfigurationError as exc:
        connection.send({"kind": "configuration", "message": str(exc)})
    except Exception as exc:
        connection.send({"kind": "internal", "message": str(exc)[:1000]})
    finally:
        connection.close()


def _transform_worker(
    source_path: str,
    transformations: list[str],
    parameters: dict[str, object],
    connection,
    timeout: int,
) -> None:
    try:
        if os.name == "posix":
            import resource

            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout + 1))
            memory_limit = 768 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
        result = ASTTransformerEngine().transform_file(
            source_path,
            transformations,
            strip_mine_factor=int(parameters["strip_mine_factor"]),
            peel_count=int(parameters["peel_count"]),
            tile_size=int(parameters["tile_size"]),
            simd_bits=int(parameters["simd_bits"]),
            arch=str(parameters["arch"]) if parameters.get("arch") else None,
            verify=True,
            runtime_verify=False,
        )
        connection.send({"kind": "ok", "result": _transform_result_to_dict(result)})
    except CppParseError as exc:
        connection.send(
            {
                "kind": "parse",
                "diagnostics": [asdict(item) for item in exc.diagnostics],
            }
        )
    except AnalyzerConfigurationError as exc:
        connection.send({"kind": "configuration", "message": str(exc)})
    except Exception as exc:
        connection.send({"kind": "internal", "message": str(exc)[:1000]})
    finally:
        connection.close()


def _run_isolated_analysis(
    source_path: Path, *, annotate: bool, mode: str, levels: set[int], timeout: int
) -> dict[str, object]:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_analysis_worker,
        args=(str(source_path), annotate, mode, levels, sender, timeout),
        daemon=True,
    )
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            process.terminate()
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            raise TimeoutError(f"C++ analysis exceeded the {timeout}s timeout")
        payload = receiver.recv()
    except EOFError as exc:
        raise AnalysisProcessError(
            "The isolated analyzer exited without returning a result"
        ) from exc
    finally:
        receiver.close()
        if process.is_alive():
            process.join(timeout=1)
        if process.is_alive():
            process.terminate()
            process.join(timeout=1)
        process.close()

    kind = payload.get("kind")
    if kind == "ok":
        return payload["result"]
    if kind == "parse":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "C++ source contains syntax errors",
                "diagnostics": payload["diagnostics"],
            },
        )
    if kind == "configuration":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=payload.get("message", "libclang is unavailable"),
        )
    raise AnalysisProcessError(payload.get("message", "isolated analysis failed"))


def _run_isolated_transform(
    source_path: Path,
    *,
    transformations: list[str],
    parameters: dict[str, object],
    timeout: int,
) -> dict[str, object]:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=_transform_worker,
        args=(str(source_path), transformations, parameters, sender, timeout),
        daemon=True,
    )
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            process.terminate()
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            raise TimeoutError(f"AST transformation exceeded the {timeout}s timeout")
        payload = receiver.recv()
    except EOFError as exc:
        raise AnalysisProcessError(
            "The isolated transformer exited without returning a result"
        ) from exc
    finally:
        receiver.close()
        if process.is_alive():
            process.join(timeout=1)
        if process.is_alive():
            process.terminate()
            process.join(timeout=1)
        process.close()

    kind = payload.get("kind")
    if kind == "ok":
        return payload["result"]
    if kind == "parse":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "C++ source contains syntax errors",
                "diagnostics": payload["diagnostics"],
            },
        )
    if kind == "configuration":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=payload.get("message", "libclang is unavailable"),
        )
    raise AnalysisProcessError(payload.get("message", "isolated transformation failed"))


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CodeRequest(StrictModel):
    code: str = Field(min_length=1)
    annotate: bool = True
    mode: str = Field(default="annotate", pattern=r"^(annotate|rewrite|rewrite_all)$")
    levels: str = Field(
        default="1,2,3,4,5,6,7",
        description=(
            "Comma-separated level numbers to run. "
            "1=pragma-annotations, 2=compiler-reports, "
            "3=LLM intrinsics, 4=LLM portable SIMD, "
            "5=loop-transforms, 6=performance, 7=architectural"
        ),
    )


class TransformRequest(StrictModel):
    code: str = Field(min_length=1)
    transformations: list[str] = Field(min_length=1, max_length=32)
    strip_mine_factor: int = Field(default=64, ge=2, le=4096)
    peel_count: int = Field(default=4, ge=1, le=1024)
    tile_size: int = Field(default=32, ge=2, le=1024)
    simd_bits: Literal[128, 256, 512] = 256
    arch: Literal["sse", "avx2", "avx512", "neon"] | None = None


class BenchmarkRequest(StrictModel):
    original_code: str = Field(min_length=1)
    optimized_code: str = Field(min_length=1)


class CheckedTransformRequest(StrictModel):
    code: str = Field(min_length=1)
    analysis_facts: list[str] = Field(default_factory=list)
    max_attempts: int = Field(default=2, ge=1, le=3)


class FixedElementRequest(StrictModel):
    code: str = Field(min_length=1)
    loop_offset: int | None = Field(default=None, ge=0)


class NumericPortfolioRequest(StrictModel):
    code: str = Field(min_length=1)
    language: Literal["c","c++"] = "c++"


class PatternDiscoveryRequest(StrictModel):
    code: str = Field(min_length=1)


class PatternApplyRequest(StrictModel):
    code: str = Field(min_length=1)
    template_id: str = Field(min_length=1)
    loop_offset: int | None = Field(default=None, ge=0)
    force: bool = False
    floating_point_policy: Literal["exact", "mvv_tolerance", "float_tolerance"] = "exact"
    scalar_bindings: dict[str,object] | None = None


class LeadingVectorsRequest(StrictModel):
    code: str = Field(min_length=1)
    loop_offset: int | None = Field(default=None, ge=0)
    floating_point_policy: Literal["exact", "mvv_tolerance", "float_tolerance"] = "exact"
    scalar_bindings: dict[str,object] | None = None


class MetricResponse(StrictModel):
    name: str
    value: str
    description: str
    line: int
    context: str


class IssueResponse(StrictModel):
    line: int
    category_id: str
    title: str
    detail: str
    severity: str
    recommendation: str | None = None
    extra_info: str | None = None
    fix_type: str | None = None
    original_fragment: str | None = None
    suggested_rewrite: str | None = None
    auto_safe: bool = True


class DiagnosticResponse(StrictModel):
    line: int
    column: int
    severity: str
    message: str


class AlignmentPropertyResponse(StrictModel):
    loop_id: str
    function: str
    property: str
    variable: str = ""
    value: object = None


class VerificationDiffResponse(StrictModel):
    path: str = ""
    property_name: str = ""
    original_value: str = ""
    optimized_value: str = ""
    severity: str = "info"
    explanation: str = ""


class VerificationResponse(StrictModel):
    ast_equivalent: bool = True
    dfg_equivalent: bool = True
    diffs: list[VerificationDiffResponse] = []
    similarity: float = 1.0
    runtime_passed: bool | None = None
    explanation: str = ""


class TransformChangeResponse(StrictModel):
    loop_id: str
    transformation: str
    line: int
    summary: str
    original_fragment: str = ""
    transformed_fragment: str = ""


class TransformVerificationResponse(StrictModel):
    performed: bool
    passed: bool
    ast_equivalent: bool | None = None
    dfg_equivalent: bool | None = None
    similarity: float | None = None


class TransformResponse(StrictModel):
    success: bool
    has_changes: bool
    transformed_code: str
    diff: str
    changes: list[TransformChangeResponse]
    warnings: list[str]
    error: str
    verification: TransformVerificationResponse


class AnalysisResponse(StrictModel):
    issues: list[IssueResponse]
    llm_suggestions: list[IssueResponse]
    metrics: list[MetricResponse]
    diagnostics: list[DiagnosticResponse]
    alignment_properties: list[AlignmentPropertyResponse]
    annotated_code: str
    diff: str
    verification: VerificationResponse | None = None


def _validate_size(code: str, settings: Settings) -> None:
    size = len(code.encode("utf-8"))
    if size > settings.max_code_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"C++ source exceeds {settings.max_code_bytes} bytes",
        )


def _validate_analysis_source(code: str) -> None:
    # OpenMP clause alternatives (used multiple times in the pattern below)
    # reduction operator can be a symbol (+, *, -, &, |, ^, &&, ||) or identifier
    _OMP_CLAUSES = (
        r"simd|parallel\s+for|"
        r"collapse\s*\(\d+\)|"
        r"reduction\s*\((?:[+\-*&|^/]+|\w+)\s*:\s*\w+(?:\s*,\s*\w+)*\s*\)|"
        r"schedule\s*\(\w+(?:,\s*\w+)?\)|"
        r"num_threads\s*\(\d+\)"
    )
    allowed_pragma = re.compile(
        rf"#\s*pragma\s+(?:"
        rf"omp\s+(?:{_OMP_CLAUSES})(?:\s+(?:{_OMP_CLAUSES}))*"
        rf"|clang\s+loop\s+vectorize\s*\([^)]*\)"
        rf"|unroll\s+\d+"
        rf"|\w+\s+unroll\s+\d+"
        rf")"
    )
    for line_number, line in enumerate(code.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith(("#", "%:")) and not allowed_pragma.fullmatch(stripped):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Unsupported preprocessor directive at line {line_number}. "
                    "Only SIMD, OpenMP, and unroll pragmas are allowed in web input."
                ),
            )


def _runner_is_ready(settings: Settings) -> bool:
    if settings.benchmark_mode != "spool":
        return False
    heartbeat = settings.benchmark_spool_dir / "runner.ready"
    try:
        return time.time() - heartbeat.stat().st_mtime < 5
    except OSError:
        return False


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    application = FastAPI(
        title="HPC Kernel Analyzer API",
        version="2.0.1",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    application.state.settings = settings
    analysis_slots = threading.BoundedSemaphore(settings.analysis_concurrency)

    if settings.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'"
        )
        return response

    @application.get("/", include_in_schema=False)
    def frontend() -> FileResponse:
        return FileResponse(
            INDEX_FILE,
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    @application.get("/api/health")
    def health() -> dict[str, object]:
        llm_available = _llm_is_available(settings)
        return {
            "status": "ok",
            "benchmark_enabled": _runner_is_ready(settings),
            "llm_enabled": settings.llm_enabled,
            "llm_available": llm_available,
        }

    @application.get("/api/capabilities")
    def capabilities() -> dict[str, object]:
        """Describe analysis modules so the frontend does not hard-code them."""
        return _analysis_capabilities(settings)

    @application.post("/api/analyze", response_model=AnalysisResponse)
    def analyze_code(payload: CodeRequest) -> dict[str, object]:
        _validate_size(payload.code, settings)
        _validate_analysis_source(payload.code)
        levels = _parse_levels(payload.levels)
        if not analysis_slots.acquire(blocking=False):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="All analyzer workers are busy; retry shortly",
            )
        try:
            with tempfile.TemporaryDirectory(prefix="hpc-analysis-") as directory:
                source_path = Path(directory) / "source.cpp"
                source_path.write_bytes(payload.code.encode("utf-8"))
                if settings.isolate_analysis:
                    try:
                        result = _run_isolated_analysis(
                            source_path,
                            annotate=payload.annotate,
                            mode=payload.mode,
                            levels=levels,
                            timeout=settings.analysis_timeout_seconds,
                        )
                    except TimeoutError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                            detail=str(exc),
                        ) from exc
                    except AnalysisProcessError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=str(exc),
                        ) from exc
                else:
                    try:
                        result = AnalyzerEngine(NullRepository(), levels=levels).analyze(
                            source_path, annotate=payload.annotate, mode=payload.mode
                        ).to_dict()
                    except CppParseError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={
                                "message": "C++ source contains syntax errors",
                                "diagnostics": [asdict(item) for item in exc.diagnostics],
                            },
                        ) from exc
                    except AnalyzerConfigurationError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=str(exc),
                        ) from exc

            # Run compiler report analysis (Level 2) outside the temp dir
            if 2 in levels:
                try:
                    from .compiler_report import CompilerReportEngine, compiler_report_to_issues

                    engine = CompilerReportEngine()
                    reports = engine.analyze(payload.code)
                    report_issues = compiler_report_to_issues(reports)
                    if report_issues:
                        report_dicts = [asdict(i) for i in report_issues]
                        existing_issues = result.setdefault("issues", [])
                        existing_issues.extend(report_dicts)
                except Exception:
                    # Compiler report is optional — never break the main analysis
                    pass

            return result
        finally:
            analysis_slots.release()

    @application.post("/api/transform", response_model=TransformResponse)
    def transform_code(payload: TransformRequest) -> dict[str, object]:
        """Apply selected AST transformations with mandatory AST/DFG verification."""
        _validate_size(payload.code, settings)
        _validate_analysis_source(payload.code)
        transformations = list(dict.fromkeys(payload.transformations))
        allowed_transformations = {str(item["id"]) for item in AST_TRANSFORMATIONS}
        unknown_transformations = sorted(
            item for item in transformations if item not in allowed_transformations
        )
        if unknown_transformations:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Unknown AST transformations: "
                    + ", ".join(unknown_transformations)
                ),
            )
        parameters: dict[str, object] = {
            "strip_mine_factor": payload.strip_mine_factor,
            "peel_count": payload.peel_count,
            "tile_size": payload.tile_size,
            "simd_bits": payload.simd_bits,
            "arch": payload.arch,
        }
        if not analysis_slots.acquire(blocking=False):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="All analyzer workers are busy; retry shortly",
            )
        try:
            with tempfile.TemporaryDirectory(prefix="hpc-transform-") as directory:
                source_path = Path(directory) / "source.cpp"
                source_path.write_bytes(payload.code.encode("utf-8"))
                if settings.isolate_analysis:
                    try:
                        return _run_isolated_transform(
                            source_path,
                            transformations=transformations,
                            parameters=parameters,
                            timeout=settings.analysis_timeout_seconds,
                        )
                    except TimeoutError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                            detail=str(exc),
                        ) from exc
                    except AnalysisProcessError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=str(exc),
                        ) from exc

                try:
                    result = ASTTransformerEngine().transform_file(
                        source_path,
                        transformations,
                        strip_mine_factor=payload.strip_mine_factor,
                        peel_count=payload.peel_count,
                        tile_size=payload.tile_size,
                        simd_bits=payload.simd_bits,
                        arch=payload.arch,
                        verify=True,
                        runtime_verify=False,
                    )
                    return _transform_result_to_dict(result)
                except CppParseError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={
                            "message": "C++ source contains syntax errors",
                            "diagnostics": [asdict(item) for item in exc.diagnostics],
                        },
                    ) from exc
                except AnalyzerConfigurationError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=str(exc),
                    ) from exc
        finally:
            analysis_slots.release()

    @application.post("/api/benchmark")
    def run_benchmark(payload: BenchmarkRequest) -> dict[str, object]:
        _validate_size(payload.original_code, settings)
        _validate_size(payload.optimized_code, settings)
        if not _runner_is_ready(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "The isolated benchmark runner is disabled or not ready. "
                    "Use Docker Compose and wait for the runner to start."
                ),
            )
        try:
            return BenchmarkQueueClient(
                settings.benchmark_spool_dir,
                timeout_seconds=settings.benchmark_timeout_seconds,
            ).run(payload.original_code, payload.optimized_code)
        except BenchmarkQueueError as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=str(exc),
            ) from exc

    @application.post("/api/checked-transform")
    def run_checked_transform(payload: CheckedTransformRequest) -> dict[str, object]:
        """Select an offered source template, then verify it in the isolated runner."""
        from .checked_pipeline import CheckedPipeline
        from .llm_engine import LLMEngine

        _validate_size(payload.code, settings)
        if not _runner_is_ready(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The isolated benchmark runner is disabled or not ready.",
            )
        if not settings.llm_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="LLM selection is disabled.",
            )
        client = BenchmarkQueueClient(
            settings.benchmark_spool_dir,
            timeout_seconds=settings.benchmark_timeout_seconds,
        )
        return CheckedPipeline(LLMEngine(client), client).run(
            payload.code,
            analysis_facts=payload.analysis_facts,
            max_attempts=payload.max_attempts,
        )

    @application.post("/api/numeric-portfolio")
    def run_numeric_portfolio(payload: NumericPortfolioRequest) -> dict[str, object]:
        _validate_size(payload.code,settings)
        if not _runner_is_ready(settings):
            raise HTTPException(status_code=503,detail="The isolated benchmark runner is disabled or not ready.")
        client=BenchmarkQueueClient(settings.benchmark_spool_dir,timeout_seconds=max(settings.benchmark_timeout_seconds,2400))
        return client.numeric_portfolio(payload.code,language=payload.language)

    @application.post("/api/fixed-element")
    def run_fixed_element_route(payload: FixedElementRequest) -> dict[str, object]:
        """Apply the fixed-element split with a deterministic checked plan."""
        from .fixed_element_pipeline import run_fixed_element

        _validate_size(payload.code, settings)
        if not _runner_is_ready(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The isolated benchmark runner is disabled or not ready.",
            )
        client = BenchmarkQueueClient(
            settings.benchmark_spool_dir,
            timeout_seconds=settings.benchmark_timeout_seconds,
        )
        return run_fixed_element(payload.code, client, loop_offset=payload.loop_offset)

    @application.post("/api/patterns/discover")
    def discover_pattern_routes(payload: PatternDiscoveryRequest) -> dict[str, object]:
        """List applicable checked templates without invoking an LLM or runner."""
        from .pattern_service import list_patterns

        _validate_size(payload.code, settings)
        return list_patterns(payload.code)

    @application.post("/api/leading-vectors")
    def run_leading_vectors_route(payload: LeadingVectorsRequest) -> dict[str, object]:
        from .leading_vectors_pipeline import run_leading_vectors
        _validate_size(payload.code, settings)
        if not _runner_is_ready(settings):
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="The isolated benchmark runner is disabled or not ready.")
        client = BenchmarkQueueClient(settings.benchmark_spool_dir,
                                      timeout_seconds=max(settings.benchmark_timeout_seconds,2400))
        return run_leading_vectors(payload.code, client, loop_offset=payload.loop_offset,
                                  allow_numeric_tolerance=payload.floating_point_policy in {"mvv_tolerance","float_tolerance"},
                                  numeric_policy_name=payload.floating_point_policy,scalar_bindings=payload.scalar_bindings)

    @application.post("/api/patterns/apply")
    def apply_pattern_route(payload: PatternApplyRequest) -> dict[str, object]:
        """Apply one expert-selected checked template and verify it in the runner."""
        from .pattern_service import run_pattern

        _validate_size(payload.code, settings)
        if not _runner_is_ready(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The isolated benchmark runner is disabled or not ready.",
            )
        client = BenchmarkQueueClient(
            settings.benchmark_spool_dir,
            timeout_seconds=max(settings.benchmark_timeout_seconds,2400) if payload.template_id.startswith("leading_vectors.") else settings.benchmark_timeout_seconds,
        )
        return run_pattern(
            payload.code, client, template_id=payload.template_id,
            loop_offset=payload.loop_offset, force=payload.force,
            floating_point_policy=payload.floating_point_policy,
            scalar_bindings=payload.scalar_bindings,
        )

    @application.post("/api/analyze-benchmark")
    def analyze_benchmark(payload: BenchmarkRequest) -> dict[str, object]:
        """Use LLM to analyse benchmark results and suggest optimizations."""
        from .llm_engine import LLMEngine

        _validate_size(payload.original_code, settings)
        _validate_size(payload.optimized_code, settings)
        if not _runner_is_ready(settings):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The isolated benchmark runner is disabled or not ready.",
            )
        try:
            benchmark_result = BenchmarkQueueClient(
                settings.benchmark_spool_dir,
                timeout_seconds=settings.benchmark_timeout_seconds,
            ).run(payload.original_code, payload.optimized_code)
        except BenchmarkQueueError as exc:
            logger.warning("Benchmark feedback runner failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=str(exc),
            ) from exc

        engine = LLMEngine()
        try:
            analysis = engine.suggest_benchmark_analysis(
                original_code=payload.original_code,
                optimized_code=payload.optimized_code,
                benchmark_result=benchmark_result,
            )
        except Exception as exc:
            logger.exception("LLM benchmark analysis failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"LLM benchmark analysis failed: {exc}",
            ) from exc
        return {
            "analysis": analysis or "LLM analysis is disabled.",
            "benchmark": benchmark_result,
        }

    return application


app = create_app()
