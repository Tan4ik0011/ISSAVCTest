from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from pathlib import Path


class BenchmarkQueueError(RuntimeError):
    pass


class BenchmarkQueueClient:
    def __init__(self, spool_dir: str | Path, *, timeout_seconds: int = 120):
        self.spool_dir = Path(spool_dir)
        self.timeout_seconds = timeout_seconds

    def run(
        self,
        original_code: str,
        optimized_code: str,
        *,
        verification_matrix: dict[str, object] | None = None,
        checked_plan: dict[str, object] | None = None,
    ) -> dict[str, object]:
        payload = {
            "original_code": original_code,
            "optimized_code": optimized_code,
        }
        if verification_matrix is not None:
            payload["verification_matrix"] = verification_matrix
        if checked_plan is not None:
            payload["checked_plan"] = checked_plan
        return self._submit(payload)

    def compiler_report(self, source_code: str) -> dict[str, object]:
        """Compile one baseline inside the isolated runner before LLM selection."""
        return self._submit({"kind": "compiler_report", "original_code": source_code})

    def generated(self, original_code, optimized_code, *, on_progress=None, verification_profile="standard",numerical_contract=None,baseline=False,measurement_phase=None):
        return self._submit({"kind": "generated", "original_code": original_code,
                             "optimized_code": optimized_code,
                             **({"verification_profile":verification_profile} if verification_profile!="standard" else {}),
                             **({'numerical_contract':numerical_contract,'baseline':baseline} if numerical_contract else {}),
                             **({'measurement_phase':measurement_phase} if measurement_phase is not None else {})}, on_progress=on_progress,
                            timeout_seconds=600 if numerical_contract else None)

    def numeric_portfolio(self, source_code: str, *, language: str = "c++") -> dict[str, object]:
        return self._submit({"kind":"numeric_portfolio","original_code":source_code,"language":language})

    def leading_vectors(self, original_code: str, optimized_code: str, *, plan: dict[str, object],scalar_bindings:dict|None=None) -> dict[str, object]:
        """Submit the geometry-aware FP64 MVV contract to the isolated runner."""
        return self._submit({"kind": "leading_vectors", "original_code": original_code,
                             "optimized_code": optimized_code, "plan": plan,
                             **({'scalar_bindings':scalar_bindings} if scalar_bindings is not None else {})})

    def _submit(self, payload: dict[str, object], *, on_progress=None,timeout_seconds=None) -> dict[str, object]:
        inbox = self.spool_dir / "inbox"
        results = self.spool_dir / "results"
        if not inbox.is_dir() or not results.is_dir():
            raise BenchmarkQueueError(
                "Benchmark runner spool is unavailable. Start the project with Docker Compose."
            )

        job_id = uuid.uuid4().hex
        request_path = inbox / f"{job_id}.json"
        result_path = results / f"{job_id}.json"
        progress_path = results / f"{job_id}.progress.json"
        payload = {"job_id": job_id, **payload}
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{job_id}-", suffix=".tmp", dir=inbox, text=True
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary_name, 0o640)
            os.replace(temporary_name, request_path)
        except Exception:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
            raise

        deadline = time.monotonic() + (timeout_seconds or self.timeout_seconds)
        last_progress = None
        try:
            while time.monotonic() < deadline:
                if on_progress and progress_path.exists():
                    try:
                        if progress_path.stat().st_size < 10_000:
                            progress = json.loads(progress_path.read_text(encoding="utf-8"))
                            if progress != last_progress:
                                on_progress(progress)
                                last_progress = progress
                    except (OSError, ValueError):
                        pass
                if result_path.exists():
                    if result_path.stat().st_size > 1_000_000:
                        raise BenchmarkQueueError("Benchmark result exceeded the size limit")
                    result = json.loads(result_path.read_text(encoding="utf-8"))
                    if not isinstance(result, dict):
                        raise BenchmarkQueueError("Benchmark result was malformed")
                    from .execution_receipt import retain
                    return retain(self.spool_dir, payload, result)
                time.sleep(0.1)
            raise BenchmarkQueueError(
                f"Benchmark runner did not respond within {self.timeout_seconds} seconds"
            )
        finally:
            request_path.unlink(missing_ok=True)
            result_path.unlink(missing_ok=True)
            progress_path.unlink(missing_ok=True)

