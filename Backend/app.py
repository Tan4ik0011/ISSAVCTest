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
        llm_available = False
        try:
            from .llm_engine import get_llm_engine
            llm_available = get_llm_engine().is_available()
        except Exception:
            pass
        return {
            "status": "ok",
            "benchmark_enabled": _runner_is_ready(settings),
            "llm_enabled": settings.llm_enabled,
            "llm_available": llm_available,
        }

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
