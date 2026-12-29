"""Two bounded domain rewrites; these proposals require isolated native checks."""

from __future__ import annotations

import re

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.source_patch_tools import identity, validate_request


def _finish(source, description, outer, replacement, family, details):
    raw = source.encode()
    start, end = outer.extent.start.offset, outer.extent.end.offset
    fields = {
        "source_sha256": digest(source),
        "start": start,
        "end": end,
        "kind": "FOR_STMT",
    }
    region_id = identity(fields)[:24]
    if not any(
        r.get("region_id") == region_id
        and r.get("start") == start
        and r.get("end") == end
        and r.get("code") == raw[start:end].decode()
        for r in description["regions"]
    ):
        raise base.UnsupportedError("No exact source-bound outer region")
    request = validate_request(
        {
            "claim": "Preserve the original iteration domain, per-cell operation order "
            "and expressions under existing TSVC allocation rules. " + details,
            "region_id": region_id,
            "replacement": replacement,
            "headers": [],
            "inputs": [],
        },
        40,
    )
    return {
        "request": request,
        "metadata": {
            "family": family,
            "source_sha256": digest(source),
            "body_bytes_unchanged": True,
            "native_verification_required": True,
            "domain_basis": details,
            "scope": "Source-derived control; no AI, SIMD or speed claim",
        },
    }


def _assignment(body):
    statements = base._children(body)
    if len(statements) != 1 or statements[0].kind.name != "BINARY_OPERATOR":
        raise base.UnsupportedError("Require exactly one pure matrix assignment")
    operator, left, right = base._operator(statements[0])
    if operator != "=":
        raise base.UnsupportedError("Require a simple matrix assignment")
    output, first, second = base._matrix(left)
    return output, first, second, right


def _guarded(source, description, outer, raw):
    column, _, outer_body, outer_header = base._loop(outer, raw)
    statements = base._children(outer_body)
    if len(statements) != 1 or statements[0].kind.name != "IF_STMT":
        raise base.UnsupportedError("Require one guarded inner loop")
    parts = base._children(statements[0])
    if len(parts) != 2 or parts[1].kind.name != "COMPOUND_STMT":
        raise base.UnsupportedError("Guard must have a braced then body and no else")
    comparison, lhs, rhs = base._operator(base._unwrap(parts[0]))
    if comparison != ">":
        raise base.UnsupportedError("Only a matrix-cell > zero guard is supported")
    guard_base, first, second = base._matrix(lhs)
    if first != ["0"] or second != [column]:
        raise base.UnsupportedError("Guard must read fixed row zero in the same column")
    if base._tokens(rhs) not in (["0."], ["0.0"], ["0.0f"], ["(", "real_t", ")", "0."]):
        raise base.UnsupportedError(
            "Only the original literal-zero comparison is supported"
        )
    guarded = base._children(parts[1])
    if len(guarded) != 1 or guarded[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Guard body must contain exactly one loop")
    row, lower, body, inner_header = base._loop(guarded[0], raw)
    if row == column or lower < 1:
        raise base.UnsupportedError("Distinct indices; row zero must stay untouched")
    output, first, second, right = _assignment(body)
    if first != [row] or second != [column]:
        raise base.UnsupportedError("Store must vary once per row and column")
    base._expression(right, row, column, output)
    condition = raw[parts[0].extent.start.offset : parts[0].extent.end.offset].decode()
    body_text = raw[body.extent.start.offset : body.extent.end.offset].decode()
    replacement = inner_header + "{\n" + outer_header + "{\nif (" + condition
    replacement += ") " + body_text + "\n}\n}"
    return _finish(
        source,
        description,
        outer,
        replacement,
        "guarded_independent_columns",
        f"Guard {guard_base}[0][{column}] "
        "is unchanged by all writes at rows >=1; preserve guard and body.",
    )


def _triangular(source, description, outer, raw):
    column, lower, outer_body, _ = base._loop(outer, raw)
    if lower != 0:
        raise base.UnsupportedError("Triangular family requires zero outer lower bound")
    statements = base._children(outer_body)
    if len(statements) != 1 or statements[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Require one triangular inner loop")
    inner = statements[0]
    parts = base._children(inner)
    if [p.kind.name for p in parts] != [
        "DECL_STMT",
        "BINARY_OPERATOR",
        "UNARY_OPERATOR",
        "COMPOUND_STMT",
    ]:
        raise base.UnsupportedError("Require a braced counted triangular loop")
    declarations = base._children(parts[0])
    if len(declarations) != 1 or declarations[0].type.spelling != "int":
        raise base.UnsupportedError("One local int index is required")
    row = declarations[0].spelling
    if row == column:
        raise base.UnsupportedError("Triangular indices must differ")
    body = parts[3]
    header_tokens = [
        t.spelling
        for t in inner.get_tokens()
        if t.extent.start.offset < body.extent.start.offset and t.kind.name != "COMMENT"
    ]
    pattern = (
        rf"for \( int {re.escape(row)} = {re.escape(column)} ; "
        rf"{re.escape(row)} < (LEN_2D|[0-9]+) ; "
        rf"(?:\+\+ {re.escape(row)}|{re.escape(row)} \+\+) \)"
    )
    match = re.fullmatch(pattern, " ".join(header_tokens))
    if not match:
        raise base.UnsupportedError("Require exact domain 0<=column<=row<extent")
    # Resolve both upper bounds to the same immutable global (or literal256).
    _, _, outer_limit = base._operator(base._children(outer)[1])
    _, _, inner_limit = base._operator(parts[1])
    for limit in (outer_limit, inner_limit):
        limit = base._unwrap(limit)
        if base._tokens(limit) == ["256"]:
            continue
        if (
            base._tokens(limit) != ["LEN_2D"]
            or limit.referenced is None
            or limit.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
        ):
            raise base.UnsupportedError("Triangular extent must be immutable global256")
    output, first, second, right = _assignment(body)
    if first != [row] or second != [column]:
        raise base.UnsupportedError("Triangular store must be aa-like [row][column]")
    if base._expression(right, row, column, output):
        raise base.UnsupportedError("Triangular family requires independent cells")
    body_text = raw[body.extent.start.offset : body.extent.end.offset].decode()
    replacement = (
        f"for (int {row} = 0; {row} < 256; ++{row}) {{\n"
        f"for (int {column} = 0; {column} <= {row}; ++{column}) " + body_text + "\n}"
    )
    return _finish(
        source,
        description,
        outer,
        replacement,
        "triangular_independent_cells",
        "The domain 0<=column<=row<256 is enumerated exactly once; "
        "each cell is independent and arithmetic is unchanged.",
    )


def propose(source: str, description: dict) -> dict:
    try:
        if description.get("source_sha256") != digest(source):
            raise base.UnsupportedError("Description does not match source")
        context = split_context(source)
        if not context or any(t in context[1] for t in ("#", "%:", "\\")):
            raise base.UnsupportedError("Require immutable TSVC context without directives")
        tu, function, _ = function_contract(source)
        if any(
            d.severity >= 3
            and d.location.file
            and d.location.file.name == function.location.file.name
            and d.location.offset >= function.extent.start.offset
            for d in tu.diagnostics
        ):
            raise base.UnsupportedError("Kernel-local compiler diagnostics")
        body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
        statements = base._children(body)
        loops = [s for s in statements if s.kind.name == "FOR_STMT"]
        if len(loops) != 1:
            raise base.UnsupportedError("Require one top-level nest")
        outer = loops[0]
        base._environment(statements, outer)
        failures = []
        for builder in (_guarded, _triangular):
            try:
                proposal = builder(source, description, outer, source.encode())
                return {
                    "supported": True,
                    "proposals": [proposal],
                    "unsupported_reason": None,
                }
            except (ValueError, KeyError, StopIteration) as exc:
                failures.append(str(exc))
        raise base.UnsupportedError("; ".join(failures))
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
