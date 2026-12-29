"""Bounded source-preserving PolyBench init/reduction schedule controls."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

CASES = (
    "gemm",
    "2mm",
    "3mm",
    "symm",
    "syrk",
    "syr2k",
    "trmm",
    "atax",
    "bicg",
    "mvt",
    "gemver",
    "gesummv",
    "jacobi-2d",
    "seidel-2d",
    "fdtd-2d",
)
TOKEN = re.compile(
    r"/\*.*?\*/|//[^\n]*|[A-Za-z_]\w*|\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\+\+|\+=|\*=|<=|>=|==|!=|[^\s]",
    re.S,
)


class UnsupportedError(ValueError):
    pass


@dataclass
class Node:
    kind: str
    start: int
    end: int
    children: list
    header: str = ""


def _parse(source):
    tokens = [
        (m.group(), m.start(), m.end())
        for m in TOKEN.finditer(source)
        if not m.group().startswith(("/*", "//"))
    ]
    position = 0

    def statement():
        nonlocal position
        if position >= len(tokens):
            raise UnsupportedError("Incomplete statement")
        token, start, _ = tokens[position]
        if token == "{":
            position += 1
            children = []
            while position < len(tokens) and tokens[position][0] != "}":
                children.append(statement())
            if position >= len(tokens):
                raise UnsupportedError("Unclosed block")
            end = tokens[position][2]
            position += 1
            return Node("block", start, end, children)
        if token == "for":
            position += 1
            if tokens[position][0] != "(":
                raise UnsupportedError("Missing for header")
            depth = 0
            while position < len(tokens):
                value = tokens[position][0]
                depth += (value == "(") - (value == ")")
                position += 1
                if depth == 0:
                    break
            header_end = tokens[position - 1][2]
            child = statement()
            return Node("for", start, child.end, [child], source[start:header_end])
        begin = position
        while position < len(tokens) and tokens[position][0] != ";":
            if tokens[position][0] in {"{", "}", "for", "if", "while", "return"}:
                raise UnsupportedError("Unsupported statement/control")
            position += 1
        if position >= len(tokens):
            raise UnsupportedError("Unterminated expression")
        position += 1
        return Node("expression", tokens[begin][1], tokens[position - 1][2], [])

    result = []
    while position < len(tokens):
        result.append(statement())
    return result


def _text(source, node):
    return source[node.start : node.end]


def _loop(node):
    if node.kind != "for":
        raise UnsupportedError("Require counted loop")
    text = re.sub(r"\s+", "", node.header)
    match = re.fullmatch(
        r"for\(([A-Za-z_]\w*)=0;\1<(_PB_[A-Z0-9_]+);(?:\+\+\1|\1\+\+)\)", text
    )
    if not match:
        raise UnsupportedError("Require rectangular zero-based +1 loop")
    return match[1], match[2], node.children[0]


def _assignment(source, node):
    if node.kind != "expression":
        raise UnsupportedError("Require matrix assignment")
    text = re.sub(r"\s+", "", _text(source, node))
    match = re.fullmatch(
        r"([A-Za-z_]\w*)\[([A-Za-z_]\w*)\]\[([A-Za-z_]\w*)\](=|\*=|\+=)(.+);", text
    )
    if not match:
        raise UnsupportedError("Require direct two-dimensional store")
    return match.groups()


def _pure(rhs, output, row, column, reduction, *, initializer=False):
    if "++" in rhs or "--" in rhs:
        raise UnsupportedError("Scalar mutation is not pure arithmetic")
    if initializer and re.fullmatch(r"SCALAR_VAL\([0-9]+(?:\.[0-9]*)?\)", rhs):
        return
    accesses = list(re.finditer(r"([A-Za-z_]\w*)\[([A-Za-z_]\w*)\]\[([A-Za-z_]\w*)\]", rhs))
    remainder = rhs
    for access in reversed(accesses):
        name, first, second = access.groups()
        if first not in {row, column, reduction} or second not in {row, column, reduction}:
            raise UnsupportedError("Unknown subscript")
        if name == output and (first, second) != (row, column):
            raise UnsupportedError("Cross-cell output dependence")
        if initializer:
            raise UnsupportedError("Initializer must not read arrays")
        remainder = remainder[: access.start()] + "1" + remainder[access.end() :]
    if any(c in remainder for c in "[];=,&|?:") or re.search(r"[A-Za-z_]\w*\(", remainder):
        raise UnsupportedError("Calls, effects and unknown addressing unsupported")
    if not re.fullmatch(r"[A-Za-z0-9_().+*/-]+", remainder):
        raise UnsupportedError("Unsupported expression")
    identifiers = set(re.findall(r"[A-Za-z_]\w*", remainder))
    if identifiers - {"alpha", "beta"}:
        raise UnsupportedError("Unknown scalar dependency")


def _transform_stage(source, outer):
    row, _, middle = _loop(outer)
    column, _, body = _loop(middle)
    if body.kind != "block" or len(body.children) != 2:
        raise UnsupportedError("Require init then one reduction")
    init, reduce_loop = body.children
    output, first, second, init_op, init_rhs = _assignment(source, init)
    reduction, _, update = _loop(reduce_loop)
    if len({row, column, reduction}) != 3:
        raise UnsupportedError("Loop variables must differ")
    other, rfirst, rsecond, op, rhs = _assignment(source, update)
    if (first, second) != (row, column) or (other, rfirst, rsecond, op) != (
        output,
        row,
        column,
        "+=",
    ):
        raise UnsupportedError("Require one accumulator per output cell")
    if init_op not in {"=", "*="}:
        raise UnsupportedError("Unknown initialization")
    _pure(init_rhs, output, row, column, reduction, initializer=True)
    _pure(rhs, output, row, column, reduction)
    replacement = (
        outer.header
        + " {\n"
        + middle.header
        + " "
        + _text(source, init)
        + "\n"
        + reduce_loop.header
        + " {\n"
        + middle.header
        + " "
        + _text(source, update)
        + "\n}\n}"
    )
    return replacement


def propose(source):
    if source.count("#pragma scop") != 1 or source.count("#pragma endscop") != 1:
        raise UnsupportedError("Require one marked kernel")
    start = source.index("#pragma scop") + len("#pragma scop")
    end = source.index("#pragma endscop")
    contexts = []
    corpus = Path(__file__).resolve().parents[1] / "examples/polybench"
    for path in corpus.rglob("*.c"):
        original = path.read_text(encoding="utf-8")
        if original.count("#pragma scop") == original.count("#pragma endscop") == 1:
            lo = original.index("#pragma scop") + len("#pragma scop")
            hi = original.index("#pragma endscop")
            contexts.append((original[:lo], original[hi:]))
    if (source[:start], source[end:]) not in contexts:
        raise UnsupportedError("Require unchanged upstream allocation/call context")
    region = source[start:end]
    stages = _parse(region)
    local_prefix = source[source.rfind("{", 0, start):start]
    locals_ = set()
    for declaration in re.findall(r"\bint\s+([A-Za-z_][\w\s,]*);", local_prefix):
        locals_.update(v.strip() for v in declaration.split(","))
    for stage in stages:
        row, _, middle = _loop(stage)
        column, _, body = _loop(middle)
        if body.kind != "block" or len(body.children) != 2:
            raise UnsupportedError("Expected initialization/reduction block")
        reduction, _, _ = _loop(body.children[1])
        if not {row, column, reduction} <= locals_:
            raise UnsupportedError("Loop indices must be kernel-local int variables")
    # Whole region must match, preserving inter-stage ordering.
    replacements = [_transform_stage(region, stage) for stage in stages]
    # Distinct allocator declarations in the original main establish this bounded contract.
    allocations = re.findall(r"POLYBENCH_2D_ARRAY_DECL\(\s*([A-Za-z_]\w*)\s*,", source)
    if not allocations or len(set(allocations)) != len(allocations):
        raise UnsupportedError("Require distinct PolyBench main allocations")
    references = set(re.findall(r"([A-Za-z_]\w*)\s*\[", region))
    if references - set(allocations):
        raise UnsupportedError("Kernel uses a base outside distinct main allocations")
    return source[:start] + "\n" + "\n".join(replacements) + "\n" + source[end:], len(
        stages
    )


def generate(root: Path, output: Path):
    if output.exists():
        raise ValueError("Use a fresh candidate directory")
    output.mkdir(parents=True)
    rows = []
    for case in CASES:
        paths = list(root.rglob(case + ".c"))
        if len(paths) != 1:
            raise ValueError("Missing or ambiguous source: " + case)
        path = paths[0]
        source = path.read_text(encoding="utf-8")
        row = {
            "case": case,
            "source": path.as_posix(),
            "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
        }
        try:
            candidate, stages = propose(source)
            (output / (case + ".c")).write_text(candidate, encoding="utf-8")
            row.update(
                status="candidate",
                stages=stages,
                candidate_sha256=hashlib.sha256(candidate.encode()).hexdigest(),
                proof_scope="Distinct main allocations; per-cell reduction order preserved",
            )
        except UnsupportedError as exc:
            row.update(status="unsupported", reason=str(exc))
        rows.append(row)
    (output / "manifest.json").write_text(json.dumps({"cases": rows}, indent=2))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(generate(args.root, args.output), indent=2))
