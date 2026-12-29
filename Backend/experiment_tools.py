"""Bounded tools; model text cannot select compiler flags, commands or mounts."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from pathlib import Path

from Backend.atomic_json import write_json

ROOT = Path(__file__).resolve().parents[1]
FUNCTIONS = {"fabs", "sqrt", "fmin", "fmax", "copysign", "isnan", "isinf", "signbit"}
TOKEN = re.compile(
    r"\s+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?"
    r"|std::[a-z]+|[a-zA-Z_][a-zA-Z_0-9]*|<=|>=|==|!=|&&|\|\|"
    r"|[()+*/<>,?:!\-]"
)


def validate_intrinsic(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(
        r"_mm(?:256|512)?_[a-zA-Z0-9_]{1,90}", name
    ):
        raise ValueError("Expected one Intel SIMD intrinsic name")
    return name


def validate_hypothesis(request: dict) -> dict:
    if not isinstance(request, dict) or set(request) != {"original", "proposed", "dtype"}:
        raise ValueError("Expected original, proposed and dtype only")
    if request["dtype"] not in ("float", "double"):
        raise ValueError("dtype must be float or double")
    for field in ("original", "proposed"):
        value = request[field]
        if not isinstance(value, str) or not 1 <= len(value) <= 512:
            raise ValueError("Expression length must be 1..512")
        tokens = list(TOKEN.finditer(value))
        if "".join(token.group() for token in tokens) != value:
            raise ValueError("Expression contains unsupported syntax")
        if any(item in value for item in ("++", "--", "/*", "//")):
            raise ValueError("Side effects and comments are forbidden")
        for token in tokens:
            word = token.group()
            if (
                re.match(r"[a-zA-Z_]", word)
                and word not in {"x", "y"}
                and word not in {"std::" + function for function in FUNCTIONS}
            ):
                raise ValueError("Only x, y and documented std math calls are allowed")
    return dict(request)


class ExperimentTools:
    """Each invocation retains request/result; no hidden retries or cached execution."""

    def __init__(self, output: Path, timeout: int = 120):
        self.output = Path(output).resolve()
        self.output.relative_to(ROOT)
        self.timeout = max(10, min(int(timeout), 300))

    def lookup(self, name: str) -> dict:
        return self._invoke({"tool": "lookup", "name": validate_intrinsic(name)})

    def hypothesis(self, request: dict) -> dict:
        return self._invoke({"tool": "hypothesis", **validate_hypothesis(request)})

    def _invoke(self, request: dict) -> dict:
        folder = self.output / uuid.uuid4().hex
        folder.mkdir(parents=True)
        write_json(folder / "request.json", request)
        relative = folder.relative_to(ROOT).as_posix()
        args = [
            "docker",
            "compose",
            "run",
            "--rm",
            "--no-deps",
            "--pull",
            "never",
            "-T",
            "--name",
            "isac-experiment-" + folder.name,
        ]
        for name in ("Backend", "eval"):
            args += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
        args += [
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
            "eval.tsvc151.experiment_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as log:
                process = subprocess.run(
                    args,
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=False,
                )
            if process.returncode:
                raise RuntimeError("Experiment runner failed; inspect runner.log")
            result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        except subprocess.TimeoutExpired:
            # Killing compose alone would leave the isolated workload running.
            subprocess.run(
                ["docker", "rm", "-f", "isac-experiment-" + folder.name],
                cwd=ROOT,
                capture_output=True,
                timeout=15,
                check=False,
            )
            raise
        expected = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        if result.get("request_sha256") != expected:
            raise RuntimeError("Experiment result does not match request")
        return {**result, "artifact_directory": str(folder)}
