"""Small ordinary C++ hypotheses; compilation/execution are isolated-runner only."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from pathlib import Path

from Backend.atomic_json import write_json

ROOT = Path(__file__).resolve().parents[2]
ARRAYS = tuple("abcdef")
_COMMENTS_AND_LITERALS = re.compile(
    r'(?:u8|u|U|L)?R"(?P<delimiter>[^\s()\\]{0,16})\(.*?\)(?P=delimiter)"'
    r'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*.*?\*/',
    re.S,
)


def without_comments(text):
    """Retain string/character/raw literals when ignoring C++ comments."""
    return _COMMENTS_AND_LITERALS.sub(
        lambda match: (
            re.sub(r"[^\n]", " ", match[0])
            if match[0].startswith(("//", "/*"))
            else match[0]
        ),
        text,
    )


def body_tokens(body):
    """Formatting/comment differences do not make an identity a transformation."""
    clean = without_comments(body)
    return tuple(re.findall(r"\w+|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||[^\s]", clean))


def validate_request(request):
    if not isinstance(request, dict) or not {
        "claim",
        "original",
        "proposed",
    } <= request.keys() <= {"claim", "original", "proposed", "inputs"}:
        raise ValueError("Expected claim, original/proposed C++ bodies, optional inputs")
    if (
        not isinstance(request["claim"], str)
        or not 1 <= len(request["claim"].strip()) <= 1600
    ):
        raise ValueError("State the concrete assumption in claim (1..1600 characters)")
    for key in ("original", "proposed"):
        body = request[key]
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 16000:
            raise ValueError("Each C++ body must contain 1..16000 characters")
        if any(token in body for token in ("#", "%:", "\\")) or re.search(
            r"\b(?:asm|__asm__?|__attribute__|new|delete|static|thread_local|"
            r"volatile|restrict|__restrict__?|throw|try|catch)\b",
            without_comments(body),
        ):
            raise ValueError("No directives, allocation, assembly, state or alias promises")
    inputs = request.get("inputs", [])
    if not isinstance(inputs, list) or len(inputs) > 8:
        raise ValueError("At most 8 explicit input states are supported")
    normalized = []
    for row in inputs:
        if not isinstance(row, dict) or not {"n"} <= row.keys() <= {"n", *ARRAYS}:
            raise ValueError("Explicit input: {n:40|80,a:hex_fill_or_array,...f:...}")
        if type(row["n"]) is not int or row["n"] not in (40, 80):
            raise ValueError("Explicit state n must be 40 or 80")
        state = {"n": row["n"]}
        for name in ARRAYS:
            if name not in row:
                continue
            values = row[name]
            if isinstance(values, str):
                values = [values] * row["n"]
            if not isinstance(values, list) or len(values) != row["n"]:
                raise ValueError(
                    f"Array {name} must contain exactly n hex values or one hex fill"
                )
            if any(
                not isinstance(v, str) or not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,8}", v)
                for v in values
            ):
                raise ValueError(
                    "Explicit float32 inputs are hexadecimal bits, not decimal values"
                )
            state[name] = [
                v.removeprefix("0x").removeprefix("0X").lower().zfill(8) for v in values
            ]
        normalized.append(state)
    return {**request, "inputs": normalized}


class CppProbeTools:
    def __init__(self, output, timeout=120):
        self.output = Path(output).resolve()
        self.output.relative_to(ROOT)
        if timeout < 1:
            raise ValueError("No experiment time remains")
        self.timeout = min(float(timeout), 180)

    def lookup(self, name):
        from eval.tsvc151.early_tools import EarlyTools

        return EarlyTools(self.output, self.timeout).lookup(name)

    def hypothesis(self, request):
        request = validate_request(request)
        if body_tokens(request["original"]) == body_tokens(request["proposed"]):
            return {
                "status": "non_distinguishing_hypothesis",
                "executed": False,
                "proof": False,
                "error": "Original/proposed have identical C++ tokens. "
                "State a concrete changed expression or computation to compare.",
            }
        folder = self.output / uuid.uuid4().hex
        folder.mkdir(parents=True)
        write_json(folder / "request.json", request)
        relative = folder.relative_to(ROOT).as_posix()
        container = "isac-cpp-probe-" + folder.name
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
            container,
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
            "eval.tsvc151.cpp_probe_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as log:
                completed = subprocess.run(
                    args,
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=False,
                )
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "rm", "-f", container],
                capture_output=True,
                timeout=15,
                check=False,
            )
            raise
        if completed.returncode:
            raise RuntimeError(
                "C++ probe infrastructure failed; inspect " + str(folder / "runner.log")
            )
        result = json.loads((folder / "result.json").read_text("utf-8"))
        expected = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        if result.get("request_sha256") != expected:
            raise RuntimeError("C++ probe reply binding differs")
        return {**result, "artifact_directory": str(folder)}
