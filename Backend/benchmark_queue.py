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
    ) -> dict[str, object]:
        inbox = self.spool_dir / "inbox"
        results = self.spool_dir / "results"
        if not inbox.is_dir() or not results.is_dir():
            raise BenchmarkQueueError(
                "Benchmark runner spool is unavailable. Start the project with Docker Compose."
            )

        job_id = uuid.uuid4().hex
        request_path = inbox / f"{job_id}.json"
        result_path = results / f"{job_id}.json"
        payload = {
            "job_id": job_id,
            "original_code": original_code,
            "optimized_code": optimized_code,
        }
        if verification_matrix is not None:
            payload["verification_matrix"] = verification_matrix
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

        deadline = time.monotonic() + self.timeout_seconds
        try:
            while time.monotonic() < deadline:
                if result_path.exists():
                    if result_path.stat().st_size > 1_000_000:
                        raise BenchmarkQueueError("Benchmark result exceeded the size limit")
                    result = json.loads(result_path.read_text(encoding="utf-8"))
                    if not isinstance(result, dict):
                        raise BenchmarkQueueError("Benchmark result was malformed")
                    return result
                time.sleep(0.1)
            raise BenchmarkQueueError(
                f"Benchmark runner did not respond within {self.timeout_seconds} seconds"
            )
        finally:
            request_path.unlink(missing_ok=True)
            result_path.unlink(missing_ok=True)

