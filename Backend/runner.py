from __future__ import annotations

import json
import copy
import os
import signal
import tempfile
import time
import threading
from pathlib import Path

from .benchmarker import (
    BenchmarkEngine, BenchmarkPolicyError, BenchmarkStageError, CompilerConfig,
    validate_benchmark_source,
)
from .checked_compiler_feedback import (
    checked_pair_feedback, collect_compiler_reports, polly_pair_feedback,
)
from .vector_verification_matrix import verification_matrix_from_dict
from .checked_transformations import (
    PlanRejected, SPLIT_FIXED_ELEMENT, parse_transformation_plan,
)


_STOP = False


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _request_stop(signum: int, frame: object) -> None:
    global _STOP
    _STOP = True


def _atomic_json_write(path: Path, payload: dict[str, object]) -> None:
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent, text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary_name, 0o640)
        result_uid = int(os.getenv("BENCHMARK_RESULT_UID", "10001"))
        result_gid = int(os.getenv("BENCHMARK_RESULT_GID", "10001"))
        os.chown(temporary_name, result_uid, result_gid)
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def run_forever() -> None:
    spool = Path(os.getenv("BENCHMARK_SPOOL_DIR", "/spool"))
    inbox = spool / "inbox"
    working = spool / "working"
    results = spool / "results"
    for directory in (inbox, working, results):
        directory.mkdir(parents=True, exist_ok=True)
    heartbeat = spool / "runner.ready"

    for active_path in working.glob("*.json"):
        destination = inbox / active_path.name
        if destination.exists():
            active_path.unlink(missing_ok=True)
        else:
            os.replace(active_path, destination)

    cutoff = time.time() - 3600
    for stale_result in results.glob("*.json"):
        try:
            if stale_result.stat().st_mtime < cutoff:
                stale_result.unlink()
        except FileNotFoundError:
            pass

    sandbox_uid = int(os.getenv("BENCHMARK_SANDBOX_UID", "10002"))
    sandbox_gid = int(os.getenv("BENCHMARK_SANDBOX_GID", "10002"))
    performance_samples = _env_int("BENCHMARK_SAMPLES", 15, 9, 51)
    if performance_samples % 2 == 0:
        performance_samples += 1 if performance_samples < 51 else -1
    adaptive_max_samples = _env_int(
        "BENCHMARK_ADAPTIVE_MAX_SAMPLES", 31, performance_samples, 51
    )
    if adaptive_max_samples % 2 == 0:
        adaptive_max_samples += 1 if adaptive_max_samples < 51 else -1
    engine = BenchmarkEngine(
        sandbox_uid=sandbox_uid,
        sandbox_gid=sandbox_gid,
        performance_samples=performance_samples,
        adaptive_max_samples=adaptive_max_samples,
        adaptive_cv_trigger=_env_float(
            "BENCHMARK_ADAPTIVE_CV_TRIGGER", 0.10, 0.01, 1.0
        ),
        adaptive_iteration_multiplier=_env_int(
            "BENCHMARK_ADAPTIVE_ITERATION_MULTIPLIER", 3, 1, 8
        ),
        warmup_samples=_env_int("BENCHMARK_WARMUP_SAMPLES", 3, 1, 10),
        benchmark_iterations=_env_int("BENCHMARK_ITERATIONS", 8, 1, 100),
    )

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    last_heartbeat = 0.0
    def keep_ready():
        while not _STOP:
            heartbeat.touch()
            time.sleep(1)
    threading.Thread(target=keep_ready, daemon=True, name="runner-heartbeat").start()
    while not _STOP:
        now = time.monotonic()
        if now - last_heartbeat >= 1:
            heartbeat.touch()
            last_heartbeat = now
        request_files = sorted(inbox.glob("*.json"), key=lambda item: item.stat().st_mtime)
        if not request_files:
            time.sleep(0.1)
            continue

        request_path = request_files[0]
        if request_path.stat().st_size > 500_000:
            request_path.unlink(missing_ok=True)
            continue
        active_path = working / request_path.name
        try:
            os.replace(request_path, active_path)
        except FileNotFoundError:
            continue

        job_id = active_path.stem
        payload = {}
        try:
            payload = json.loads(active_path.read_text(encoding="utf-8"))
            if payload.get("job_id") != job_id:
                raise ValueError("job id mismatch")
            original_code = payload["original_code"]
            if not isinstance(original_code, str):
                raise TypeError("source field must be a string")
            if payload.get("kind") == "generated":
                from .generated_runner import run_generated_job
                if set(payload) - {"job_id", "kind", "original_code", "optimized_code", "verification_profile","numerical_contract","baseline","measurement_phase"}:
                    raise BenchmarkPolicyError("generated job has unexpected fields")
                if not isinstance(payload["optimized_code"], str):
                    raise BenchmarkPolicyError("candidate must be a string")
                def progress(stage):
                    _atomic_json_write(results / f"{job_id}.progress.json", {"stage": stage, "time": time.time()})
                result = run_generated_job(engine, original_code, payload["optimized_code"], progress,
                                           verification_profile=payload.get("verification_profile","standard"),
                                           numerical_contract=payload.get('numerical_contract'),baseline=payload.get('baseline',False),
                                           measurement_phase=payload.get('measurement_phase'))
            elif payload.get("kind") == "compiler_report":
                if set(payload) != {"job_id", "kind", "original_code"}:
                    raise BenchmarkPolicyError("compiler report has unexpected fields")
                validate_benchmark_source(original_code, max_bytes=engine.max_code_bytes)
                _, feedback = collect_compiler_reports(
                    original_code, sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
                )
                result = {"success": True, "compiler_feedback": feedback}
            elif payload.get("kind") == "numeric_portfolio":
                from .egunov_optimizer import run_numeric_portfolio_job
                if set(payload)!={"job_id","kind","original_code","language"}:
                    raise BenchmarkPolicyError("numeric portfolio job has unexpected fields")
                result=run_numeric_portfolio_job(engine,original_code,payload["language"])
            elif payload.get("kind") == "leading_vectors":
                from .leading_vectors_runner import run_leading_vectors_job
                if set(payload) not in ({"job_id", "kind", "original_code", "optimized_code", "plan"},{"job_id", "kind", "original_code", "optimized_code", "plan","scalar_bindings"}):
                    raise BenchmarkPolicyError("MVV job has unexpected fields")
                if not isinstance(payload["optimized_code"], str):
                    raise BenchmarkPolicyError("MVV candidate source must be a string")
                result = run_leading_vectors_job(engine, original_code, payload["optimized_code"], payload["plan"],scalar_bindings=payload.get('scalar_bindings'))
            elif payload.get("kind") in (None, "benchmark"):
                optimized_code = payload["optimized_code"]
                if not isinstance(optimized_code, str):
                    raise TypeError("candidate source must be a string")
                matrix_payload = payload.get("verification_matrix")
                if matrix_payload is not None and not isinstance(matrix_payload, dict):
                    raise TypeError("verification_matrix must be an object")
                matrix = (
                    verification_matrix_from_dict(matrix_payload)
                    if matrix_payload is not None else None
                )
                checked_payload = payload.get("checked_plan")
                checked_plan = (
                    parse_transformation_plan(checked_payload)
                    if checked_payload is not None else None
                )
                result = engine.run(
                    original_code,
                    optimized_code,
                    verification_matrix=matrix,
                    checked_plan=checked_plan,
                )
                if checked_plan is not None and result.get("validation_passed") is True:
                    try:
                        result["compiler_feedback"] = checked_pair_feedback(
                            original_code, checked_plan,
                            sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
                        )
                    except (PlanRejected, OSError, ValueError) as exc:
                        result["compiler_feedback_error"] = str(exc)[:500]
                    if checked_plan.template_id == SPLIT_FIXED_ELEMENT:
                        try:
                            polly = polly_pair_feedback(
                                original_code, checked_plan,
                                sandbox_uid=sandbox_uid, sandbox_gid=sandbox_gid,
                            )
                            if polly.get("status") == "available":
                                flags = tuple(polly["flags"])
                                polly_engine = copy.copy(engine)
                                polly_engine.configs = (
                                    CompilerConfig("Clang+Polly -O3", "clang++", flags),
                                )
                                measured = polly_engine.run(
                                    original_code, optimized_code, checked_plan=checked_plan,
                                )
                                polly["correctness"] = measured.get("validation_passed")
                                polly["performance"] = [
                                    {key: row.get(key) for key in (
                                        "config", "valid", "original", "optimized",
                                        "speedup", "speedup_ci_low",
                                        "speedup_ci_high", "speedup_cv", "sample_count",
                                    )} for row in measured.get("results", [])
                                ]
                                if measured.get("validation_passed") is not True:
                                    polly["status"] = "verification_failed"
                                    polly["reason"] = str(measured.get("error", ""))[:300]
                            result["polly"] = polly
                        except Exception as exc:
                            result["polly"] = {"status": "not_run", "reason": str(exc)[:300]}
            else:
                raise BenchmarkPolicyError("unknown runner job kind")
        except (BenchmarkPolicyError, PlanRejected) as exc:
            result = {
                "success": False,
                "failure_stage": "policy",
                "error": f"runner rejected the job: {exc}",
            }
        except BenchmarkStageError as exc:
            result = {
                "success": False,
                "failure_stage": exc.stage,
                "error": str(exc),
            }
        except Exception as exc:
            result = {"success": False, "error": f"runner rejected the job: {exc}"}
        finally:
            active_path.unlink(missing_ok=True)

        from .execution_receipt import native_origin
        result['native_origin'] = native_origin(payload, job_id)
        _atomic_json_write(results / f"{job_id}.json", result)


if __name__ == "__main__":
    run_forever()
