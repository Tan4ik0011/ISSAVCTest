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
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .analyzer import AnalyzerConfigurationError, AnalyzerEngine, CppParseError
from .benchmark_queue import BenchmarkQueueClient, BenchmarkQueueError
from .config import Settings
from .models import NullRepository
from .analyzer import _parse_levels


PROJECT_ROOT = Path(__file__).resolve().parents[1]
INDEX_FILE = PROJECT_ROOT / "index.html"
logger = logging.getLogger(__name__)


STATIC_ANALYSIS_LEVELS = frozenset({1, 2, 5, 6, 7})

ANALYSIS_MODULES: tuple[dict[str, object], ...] = (
    {"id": 1, "name": "Зависимости и рекомендации", "description": "Свойства цикла и статические рекомендации.", "group": "static", "default_enabled": True},
    {"id": 2, "name": "Диагностика GCC/Clang", "description": "Отчёты успешной и пропущенной векторизации.", "group": "static", "default_enabled": True},
    {"id": 5, "name": "Геометрия циклов", "description": "Границы, шаги и структура вложенных циклов.", "group": "static", "default_enabled": True},
    {"id": 6, "name": "Статические метрики", "description": "Bytes/FLOPs и свойства доступов.", "group": "insights", "default_enabled": True},
    {"id": 7, "name": "Память и выравнивание", "description": "Смещения, шаги, leading dimension и выравнивание.", "group": "insights", "default_enabled": True},
)
ANALYSIS_MODULE_GROUPS = (
    {"id": "static", "name": "Анализ и рекомендации"},
    {"id": "insights", "name": "Метрики и память"},
)


def _llm_is_available(settings: Settings) -> bool:
    if not settings.llm_enabled:
        return False
    try:
        from .llm_engine import get_llm_engine

        return get_llm_engine().is_available()
    except Exception:
        return False


def _analysis_capabilities() -> dict[str, object]:
    modules: list[dict[str, object]] = []
    for definition in ANALYSIS_MODULES:
        module = dict(definition)
        module["available"] = True
        module["reason"] = ""
        modules.append(module)

    return {
        "schema_version": 2,
        "groups": [dict(group) for group in ANALYSIS_MODULE_GROUPS],
        "modules": modules,
        "workflow": {
            "id": "qwen_code_generation",
            "status": "implemented",
            "available": True,
            "max_attempts": 20,
            "default_review_mode": "step",
            "plan_document": "docs/QWEN_CODE_GENERATION_PLAN.md",
        },
    }


class AnalysisProcessError(RuntimeError):
    pass


def _with_loop_evidence(source_path, result):
    """Bounded AST summaries for static-only workbench display, inside isolation."""
    from .loop_evidence import collect_loop_evidence

    try:
        evidence = collect_loop_evidence(Path(source_path))
        loops = evidence['loops'][:128]
        for loop in loops:
            text = loop.get('source') or ''
            loop['source'] = text[:4096]
            loop['source_truncated'] = len(text) > 4096
            for field in ('accesses', 'dependencies'):
                loop[field] = loop.get(field, [])[:128]
        evidence['truncated'] = len(evidence['loops']) > 128
        evidence['loops'] = loops
        return {**result, 'loop_evidence': evidence}
    except Exception:
        logger.debug('Optional workbench loop summary unavailable', exc_info=True)
        return {**result, 'loop_evidence': {'loops': [], 'status': 'unavailable'}}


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
        connection.send({"kind": "ok", "result":
                         _with_loop_evidence(source_path, result.to_dict())})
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


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CodeRequest(StrictModel):
    code: str = Field(min_length=1)
    annotate: bool = True
    mode: Literal["annotate"] = "annotate"
    levels: str = Field(
        default="1,2,5,6,7",
        description=(
            "Comma-separated level numbers to run. "
            "1=pragma-annotations, 2=compiler-reports, "
            "3/4 are retired template-selection modes; "
            "5=loop-transforms, 6=performance, 7=architectural"
        ),
    )


class BenchmarkRequest(StrictModel):
    original_code: str = Field(min_length=1)
    optimized_code: str = Field(min_length=1)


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
    loop_splits: list[dict[str, object]] = []


class AnalysisResponse(StrictModel):
    issues: list[IssueResponse]
    llm_suggestions: list[IssueResponse]
    metrics: list[MetricResponse]
    diagnostics: list[DiagnosticResponse]
    alignment_properties: list[AlignmentPropertyResponse]
    annotated_code: str
    diff: str
    verification: VerificationResponse | None = None
    loop_evidence: dict[str, object] | None = None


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


def _workbench_analysis(result: dict[str, object]) -> dict[str, object]:
    """Keep SIMD evidence; retire thread parallelism and assumed alignment advice."""
    from .workbench_policy import allowed_recommendation
    issues = []
    for original in result.get("issues", []):
        issue = dict(original)
        category = str(issue.get("category_id", ""))
        if not allowed_recommendation(issue):
            continue
        if category == "DEP_SAFE01":
            note = "Извлечённый анализ не обнаружил межитерационных зависимостей. Кандидат требует проверки на стенде."
            issue.update(detail=note, recommendation=note)
        issues.append(issue)
    metrics = []
    for original in result.get("metrics", []):
        metric = dict(original)
        if metric.get("name") == "FLOPs/iter":
            metric.update(value="неизвестно", description="Прежний эвристический счётчик не квалифицирован для входа Qwen.")
        metrics.append(metric)
    return {**result, "issues": issues, "metrics": metrics}


def create_app(settings: Settings | None = None, *, session_service=None) -> FastAPI:
    settings = settings or Settings.from_env()
    service_lock = threading.Lock()
    service_instance = session_service

    def analyze_session(source):
        with tempfile.TemporaryDirectory(prefix="qwen-analysis-") as directory:
            path = Path(directory) / "source.cpp"
            path.write_text(source, encoding="utf-8")
            if settings.isolate_analysis:
                result = _run_isolated_analysis(path, annotate=False, mode="annotate",
                    levels=STATIC_ANALYSIS_LEVELS, timeout=settings.analysis_timeout_seconds)
            else:
                result = AnalyzerEngine(NullRepository(), levels=STATIC_ANALYSIS_LEVELS).analyze(path, annotate=False).to_dict()
                result = _with_loop_evidence(path, result)
        return _workbench_analysis(result)

    def get_service():
        nonlocal service_instance
        with service_lock:
            if service_instance is None:
                from .session_service import SessionService
                service_instance = SessionService(settings, analyze_session)
            service_instance.start()
        return service_instance

    @asynccontextmanager
    async def lifespan(application):
        get_service()  # Recover persisted interrupted jobs even without a new browser request.
        yield
        service_instance.close()

    application = FastAPI(
        title="Qwen Vectorization Workbench API",
        version="2.0.1",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = settings
    from .session_api import install_session_routes
    install_session_routes(application, get_service, lambda code: _validate_size(code, settings))
    from .tsvc_dashboard import install_tsvc_routes
    install_tsvc_routes(application, get_service)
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
            "generation_context_tokens": settings.generation_context_tokens,
            "generation_max_tokens": settings.generation_max_tokens,
        }

    @application.get("/api/capabilities")
    def capabilities() -> dict[str, object]:
        """Describe analysis modules so the frontend does not hard-code them."""
        return _analysis_capabilities()

    @application.post("/api/analyze", response_model=AnalysisResponse)
    def analyze_code(payload: CodeRequest) -> dict[str, object]:
        _validate_size(payload.code, settings)
        _validate_analysis_source(payload.code)
        levels = _parse_levels(payload.levels)
        if not levels <= STATIC_ANALYSIS_LEVELS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Web analysis is static-only. Levels 3/4 (template selection) are retired.",
            )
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
                        result = _with_loop_evidence(source_path, result)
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

            return _workbench_analysis(result)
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


    return application


app = create_app()
