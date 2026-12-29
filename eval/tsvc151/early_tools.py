"""Bounded scalar/SIMD probes for the mandatory-early-experiment study.

Only the isolated runner compiles or executes supplied fragments. This DSL accepts
straight-line expressions and fixed-width loads/stores, never arbitrary C++.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.experiment_tools import validate_intrinsic

ROOT = Path(__file__).resolve().parents[2]
MATH = {
    "std::" + name
    for name in ("fabs", "sqrt", "fmin", "fmax", "copysign", "isnan", "isinf", "signbit")
}
MEMORY = {
    "_mm256_loadu_ps": ("input",),
    "_mm256_loadu_pd": ("input",),
    "_mm256_maskload_ps": ("input", "expression"),
    "_mm256_maskload_pd": ("input", "expression"),
    "_mm256_storeu_ps": ("output", "expression"),
    "_mm256_storeu_pd": ("output", "expression"),
    "_mm256_maskstore_ps": ("output", "expression", "expression"),
    "_mm256_maskstore_pd": ("output", "expression", "expression"),
}
PURE_INTRINSICS = {
    "_mm256_" + stem + suffix
    for stem in (
        "add",
        "sub",
        "mul",
        "div",
        "min",
        "max",
        "sqrt",
        "and",
        "andnot",
        "or",
        "xor",
        "cmp",
        "blendv",
        "set1",
        "setzero",
        "set",
        "setr",
    )
    for suffix in ("_ps", "_pd")
} | {
    "_mm256_castps_si256",
    "_mm256_castpd_si256",
    "_mm256_castsi256_ps",
    "_mm256_castsi256_pd",
    "_mm256_castps_pd",
    "_mm256_castpd_ps",
    "_mm256_and_si256",
    "_mm256_andnot_si256",
    "_mm256_or_si256",
    "_mm256_xor_si256",
    "_mm256_setzero_si256",
    "_mm256_set1_epi32",
    "_mm256_set1_epi64x",
    "_mm256_cmpeq_epi32",
    "_mm256_cmpgt_epi32",
    "_mm256_blendv_epi8",
    "_mm256_movemask_ps",
    "_mm256_movemask_pd",
}
TOKEN = re.compile(
    r"0[xX][0-9a-fA-F]+(?:[uU](?:[lL]{1,2})?|[lL]{1,2}[uU]?)?"
    r"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?"
    r"|std::[a-z]+|[A-Za-z_][A-Za-z_0-9]*|<=|>=|==|!=|&&|\|\|"
    r"|[()+*/<>,?:!~&|^\-\[\]]"
)
NUMERIC = re.compile(
    r"0[xX][0-9a-fA-F]+(?:[uU](?:[lL]{1,2})?|[lL]{1,2}[uU]?)?"
    r"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[fF]?"
)
BINARY = {"+", "-", "*", "/", "<", ">", "<=", ">=", "==", "!=", "&&", "||", "&", "|", "^"}


class UnsupportedHypothesisError(ValueError):
    """The bounded experiment language cannot represent this assumption."""


class _Expression:
    def __init__(self, text, *, kind, locals_, lanes):
        tokens = list(TOKEN.finditer(text))
        if re.sub(r"\s+", "", text) != "".join(t.group() for t in tokens):
            raise UnsupportedHypothesisError("Expression has unsupported tokens")
        self.tokens = [t.group() for t in tokens]
        self.position = 0
        self.kind, self.locals, self.lanes = kind, locals_, lanes

    def take(self, expected=None):
        if self.position >= len(self.tokens):
            raise UnsupportedHypothesisError("Incomplete expression")
        value = self.tokens[self.position]
        if expected is not None and value != expected:
            raise UnsupportedHypothesisError("Expected " + expected)
        self.position += 1
        return value

    def peek(self):
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def primary(self, depth):
        if depth > 24:
            raise UnsupportedHypothesisError("Expression nesting limit exceeded")
        value = self.take()
        if value in {"+", "-", "!", "~"}:
            self.primary(depth + 1)
        elif value == "(":
            self.expression(depth + 1)
            self.take(")")
        elif NUMERIC.fullmatch(value) or re.fullmatch(r"_(?:CMP|MM)_[A-Z0-9_]+", value):
            return
        elif value in MATH or value in PURE_INTRINSICS or value in MEMORY:
            if self.kind == "scalar" and value not in MATH:
                raise UnsupportedHypothesisError("Use a SIMD fragment for SIMD operations")
            self.take("(")
            memory_args = MEMORY.get(value)
            if memory_args:
                for index, parameter in enumerate(memory_args):
                    if index:
                        self.take(",")
                    if parameter == "expression":
                        self.expression(depth + 1)
                    elif self.take() not in (
                        {"x", "y", "z"} if parameter == "input" else {"out"}
                    ):
                        raise UnsupportedHypothesisError(
                            "Loads use x/y/z; stores use out only"
                        )
            elif self.peek() != ")":
                self.expression(depth + 1)
                while self.peek() == ",":
                    self.take(",")
                    self.expression(depth + 1)
            self.take(")")
        elif value in {"x", "y", "z"}:
            if self.kind == "simd":
                self.take("[")
                index = self.take()
                if not index.isdecimal() or int(index) >= self.lanes:
                    raise UnsupportedHypothesisError(
                        "Only fixed in-range lane indices are supported"
                    )
                self.take("]")
        elif value in self.locals:
            return
        else:
            raise UnsupportedHypothesisError("Unsupported identifier: " + value)

    def expression(self, depth=0):
        self.primary(depth + 1)
        while self.peek() in BINARY:
            self.take()
            self.primary(depth + 1)
        if self.peek() == "?":
            self.take("?")
            self.expression(depth + 1)
            self.take(":")
            self.expression(depth + 1)

    def validate(self):
        self.expression()
        if self.position != len(self.tokens):
            raise UnsupportedHypothesisError("Unexpected expression suffix")


def _body(text, kind, lanes):
    if not isinstance(text, str) or not 1 <= len(text) <= (
        512 if kind == "scalar" else 4096
    ):
        raise ValueError("Expression/body length exceeds the bounded tool scope")
    if any(s in text for s in ("#", "//", "/*", "++", "--", "{", "}", "\\")):
        raise UnsupportedHypothesisError(
            "Directives, blocks, comments and side effects are unsupported"
        )
    if kind == "scalar":
        _Expression(text, kind=kind, locals_=set(), lanes=lanes).validate()
        return
    parts = [part.strip() for part in text.split(";") if part.strip()]
    if not text.rstrip().endswith(";") or not 1 <= len(parts) <= 32:
        raise UnsupportedHypothesisError(
            "SIMD body needs 1..32 semicolon-terminated statements"
        )
    locals_ = set()
    written = False
    for part in parts:
        declaration = re.fullmatch(
            r"(?:__m256[di]?|float|double|int|auto)\s+([a-zA-Z][a-zA-Z0-9_]*)\s*=\s*(.+)",
            part,
            re.DOTALL,
        )
        assignment = re.fullmatch(r"([a-zA-Z][a-zA-Z0-9_]*)\s*=\s*(.+)", part, re.DOTALL)
        lane = re.fullmatch(r"out\[(\d+)\]\s*=\s*(.+)", part, re.DOTALL)
        if declaration:
            name, expression = declaration.groups()
            if name in locals_ | {"x", "y", "z", "out"}:
                raise UnsupportedHypothesisError(
                    "Local names must be unique and cannot shadow arrays"
                )
            _Expression(expression, kind=kind, locals_=locals_, lanes=lanes).validate()
            locals_.add(name)
        elif assignment:
            name, expression = assignment.groups()
            if name not in locals_:
                raise UnsupportedHypothesisError(
                    "Only declared local variables can be assigned"
                )
            _Expression(expression, kind=kind, locals_=locals_, lanes=lanes).validate()
        elif lane:
            index, expression = lane.groups()
            if int(index) >= lanes:
                raise UnsupportedHypothesisError("Output lane index is out of range")
            _Expression(expression, kind=kind, locals_=locals_, lanes=lanes).validate()
            written = True
        elif any(
            re.match(re.escape(name) + r"\s*\(", part) for name in MEMORY if "store" in name
        ):
            _Expression(part, kind=kind, locals_=locals_, lanes=lanes).validate()
            written = True
        else:
            raise UnsupportedHypothesisError(
                "Only local assignments and fixed-width output stores are supported"
            )
    if not written:
        raise UnsupportedHypothesisError(
            "Fragment must write at least one observable output"
        )


def validate_hypothesis(request):
    required = {"claim", "kind", "dtype", "original", "proposed"}
    if not isinstance(request, dict) or not required <= set(request) <= required | {
        "inputs"
    }:
        raise ValueError(
            "Expected claim, kind, dtype, original, proposed and optional inputs"
        )
    if not isinstance(request["kind"], str) or not isinstance(request["dtype"], str):
        raise ValueError("kind and dtype must be strings")
    if request["kind"] not in {"scalar", "simd"} or request["dtype"] not in {
        "float",
        "double",
    }:
        raise ValueError("Use kind scalar/simd and dtype float/double")
    if (
        not isinstance(request["claim"], str)
        or not 1 <= len(request["claim"].strip()) <= 1000
    ):
        raise ValueError("State the tested assumption in a nonempty claim")
    lanes = 1 if request["kind"] == "scalar" else (8 if request["dtype"] == "float" else 4)
    for key in ("original", "proposed"):
        _body(request[key], request["kind"], lanes)
    inputs = request.get("inputs", [])
    if not isinstance(inputs, list) or len(inputs) > 32:
        raise ValueError("At most 32 explicit input records are permitted")
    width = 8 if request["dtype"] == "float" else 16
    normalized = []
    for row_index, row in enumerate(inputs):
        if not isinstance(row, dict) or not row or set(row) - {"x", "y", "z"}:
            raise ValueError("Each input contains only x/y/z bit-pattern arrays")
        record = {}
        for name in ("x", "y", "z"):
            values = row.get(name, ["0"] * lanes)
            # A scalar hex string identifies exactly one input value. Vector
            # strings remain invalid: broadcasting could change the hypothesis.
            if request["kind"] == "scalar" and isinstance(values, str):
                values = [values]
            if not isinstance(values, list) or len(values) != lanes:
                example = json.dumps({"inputs": [{name: ["0".zfill(width)] * lanes}]})
                raise ValueError(
                    f"inputs[{row_index}].{name} must contain exactly {lanes} hexadecimal "
                    f"bit strings for {request['kind']} {request['dtype']}. "
                    f"Valid shape example: {example}. "
                    "SIMD values are never broadcast implicitly."
                )
            canonical = []
            for value in values:
                if not isinstance(value, str) or not re.fullmatch(
                    rf"(?:0[xX])?[0-9a-fA-F]{{1,{width}}}", value
                ):
                    raise ValueError("Inputs must be hexadecimal float/double bit patterns")
                canonical.append(
                    value.removeprefix("0x").removeprefix("0X").lower().zfill(width)
                )
            record[name] = canonical
        normalized.append(record)
    return {**request, "inputs": normalized}


class EarlyTools:
    def __init__(self, output: Path, timeout=120):
        self.output = Path(output).resolve()
        self.output.relative_to(ROOT)
        if timeout < 1:
            raise ValueError("No tool time remains")
        self.timeout = min(float(timeout), 300)

    def lookup(self, name):
        return self._invoke({"tool": "lookup", "name": validate_intrinsic(name)})

    def hypothesis(self, request):
        try:
            normalized = validate_hypothesis(request)
        except UnsupportedHypothesisError as error:
            return {
                "status": "unsupported_hypothesis",
                "error": str(error),
                "proof": False,
                "executed": False,
                "format_hint": (
                    "scalar: expression in x,y,z only. simd: complete semicolon-terminated "
                    "body; declare local vectors by loading x/y/z, then store into out. "
                    "No free variable v and no prose inside code. Both snippets write out."
                ),
                "simd_identity_format_only": {
                    "original": "__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out,v);",
                    "proposed": "__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out,v);",
                    "dtype": "float",
                    "note": "Identity illustrates syntax only, without a transformation.",
                },
            }
        return self._invoke({"tool": "hypothesis", **normalized})

    def _invoke(self, request):
        folder = self.output / uuid.uuid4().hex
        folder.mkdir(parents=True)
        write_json(folder / "request.json", request)
        relative = folder.relative_to(ROOT).as_posix()
        container = "isac-early-tool-" + folder.name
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
            "eval.tsvc151.early_native",
            "--output",
            "/app/" + relative,
        ]
        try:
            with (folder / "runner.log").open("w", encoding="utf-8") as stream:
                subprocess.run(
                    args,
                    cwd=ROOT,
                    stdout=stream,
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
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        expected = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        if result.get("request_sha256") != expected:
            raise RuntimeError("Tool response does not bind the actual request")
        return {**result, "artifact_directory": str(folder)}
