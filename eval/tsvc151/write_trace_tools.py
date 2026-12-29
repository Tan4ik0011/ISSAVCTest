"""Isolated, content-bound write-index tracing without changing saved candidates."""

from __future__ import annotations

import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, source_case
from eval.tsvc151.repair_patch_tools import helper_hashes as repair_hashes
from eval.tsvc151.source_patch_tools import (
    digest,
    file_sha,
    identity,
    read,
    seal,
    validate_request,
    verify_seal,
)


def helper_hashes():
    return {
        **repair_hashes(),
        **{
            n: file_sha(Path(__file__).with_name(n))
            for n in ("value_trace_tools.py", "value_trace_native.py")
        },
        **{
            n: file_sha(Path(__file__).with_name(n))
            for n in ("write_trace_tools.py", "write_trace_native.py")
        },
    }


def validate_recipe(recipe, minimum_n):
    return validate_request(
        {
            "claim": "Diagnostic observations only",
            "region_id": "0" * 24,
            "replacement": ";",
            "inputs": [recipe],
        },
        minimum_n,
    )["inputs"][0]


class WriteTraceTools:
    def __init__(self, output, source, candidate, case_id, timeout=180):
        self.output = Path(output).resolve()
        if not self.output.is_relative_to(ROOT.resolve()):
            raise ValueError("Trace output must stay inside the workspace")
        self.source, self.candidate = source, candidate
        self.case = source_case(source)
        if self.case is None or self.case["id"] != case_id:
            raise ValueError("Trace requires the pinned original SOURCE")
        # Intrinsic AST/policy validation is authoritative inside the isolated
        # runner against its actual compiler headers, before any native work.
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("Trace timeout must be positive")
        self.timeout = timeout
        self.binding = {
            "source_sha256": digest(source),
            "candidate_sha256": digest(candidate),
            "case_id": case_id,
            "helpers": helper_hashes(),
            "implementation": implementation_hash(),
        }

    def trace(self, recipe):
        recipe = validate_recipe(recipe, self.case["minimum_n"])
        payload = {"action": "trace", "binding": self.binding, "input_recipe": recipe}
        folder = self.output / identity(payload)
        if folder.exists():
            if not (folder / "receipt.json").is_file():
                raise ValueError("Incomplete trace dispatch; audit before retry")
            verify_seal(folder)
            if read(folder / "request.json") != payload:
                raise ValueError("Saved trace request differs")
            result = read(folder / "result.json")
            if result.get("binding") != self.binding or result.get(
                "request_sha256"
            ) != identity(payload):
                raise ValueError("Saved trace binding differs")
            return {
                **result,
                "cached_native_result": True,
                "compiler_work_performed": False,
            }
        folder.mkdir(parents=True)
        (folder / "source.cpp").write_bytes(self.source.encode())
        (folder / "candidate.cpp").write_bytes(self.candidate.encode())
        write_json(folder / "request.json", payload)
        write_json(folder / "reserved.json", self.binding)
        relative = folder.relative_to(ROOT.resolve()).as_posix()
        container = "isac-write-trace-" + identity(str(folder))[:20]
        command = [
            "docker",
            "compose",
            "run",
            "--rm",
            "--no-deps",
            "--pull",
            "never",
            "-T",
            "--name",
            container,
        ]
        for name in ("Backend", "eval", "work"):
            command += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
        command += [
            "-v",
            f"{folder.as_posix()}:/app/{relative}:rw",
            "-e",
            "PYTHONPATH=/app",
            "-e",
            "LLM_ENABLED=0",
            "--entrypoint",
            "python",
            "benchmark-runner",
            "-B",
            "-m",
            "eval.tsvc151.write_trace_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as log:
                subprocess.run(
                    command,
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=True,
                )
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "rm", "-f", container],
                capture_output=True,
                timeout=15,
                check=False,
            )
            raise
        result = read(folder / "result.json")
        if result.get("binding") != self.binding or result.get(
            "request_sha256"
        ) != identity(payload):
            raise ValueError("Native trace identity differs")
        seal(folder)
        return {
            **result,
            "cached_native_result": False,
            "compiler_work_performed": True,
            "artifact_directory": str(folder),
        }
