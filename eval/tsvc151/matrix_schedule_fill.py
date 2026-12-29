"""Distribute a full constant matrix fill before its diagonal overrides.

Only this bounded write-only family is recognized. The unchanged expressions
are retained; native correctness, useful SIMD and acceleration remain unverified.
"""

from __future__ import annotations

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.source_patch_tools import identity, validate_request


def _literal(node):
    node = base._unwrap(node)
    if node.kind.name in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return True
    children = base._children(node)
    if node.kind.name == "CSTYLE_CAST_EXPR":
        expressions = [c for c in children if c.kind.name != "TYPE_REF"]
        return (
            node.type.get_canonical().spelling == "float"
            and len(expressions) == 1
            and _literal(expressions[0])
        )
    if node.kind.name == "UNARY_OPERATOR":
        return (
            len(children) == 1
            and base._tokens(node)[0] in {"+", "-"}
            and _literal(children[0])
        )
    return False


def _assignment(node):
    if node.kind.name != "BINARY_OPERATOR":
        raise base.UnsupportedError("Require a simple constant matrix assignment")
    operator, left, right = base._operator(node)
    if operator != "=" or not _literal(right):
        raise base.UnsupportedError("Only unchanged literal assignments, no reads")
    return base._matrix(left)


def _full_loop(node, raw):
    variable, lower, body, header = base._loop(node, raw)
    _, _, upper = base._operator(base._children(node)[1])
    if lower != 0 or base._tokens(upper) not in (["LEN_2D"], ["256"]):
        raise base.UnsupportedError("Full equal matrix dimensions 0..256 required")
    return variable, body, header


def _statement(node, raw):
    start, end = node.extent.start.offset, node.extent.end.offset
    while raw[end : end + 1] in (b" ", b"\t", b"\r", b"\n"):
        end += 1
    if raw[end : end + 1] != b";":
        raise base.UnsupportedError("Require the exact assignment statement boundary")
    return raw[start : end + 1].decode()


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise base.UnsupportedError("Description is not bound to this source")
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
    raw = source.encode()
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    loops = [s for s in statements if s.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise base.UnsupportedError("Require one outer fill/override loop")
    outer = loops[0]
    base._environment(statements, outer)
    column, outer_body, outer_header = _full_loop(outer, raw)
    stages = base._children(outer_body)
    if len(stages) != 2 or stages[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Require one complete inner fill then one override")
    inner = stages[0]
    row, inner_body, inner_header = _full_loop(inner, raw)
    if row == column:
        raise base.UnsupportedError("Distinct scoped indices are required")
    fills = base._children(inner_body)
    if len(fills) != 1:
        raise base.UnsupportedError("Full fill body must have exactly one assignment")
    output, first, second = _assignment(fills[0])
    if sorted([first, second]) != sorted([[row], [column]]):
        raise base.UnsupportedError("Fill must write each matrix cell once")
    diagonal_base, first_diagonal, second_diagonal = _assignment(stages[1])
    if diagonal_base != output or first_diagonal != [column] or second_diagonal != [column]:
        raise base.UnsupportedError("Override must address the same matrix diagonal")
    fill_bytes = raw[inner_body.extent.start.offset : inner_body.extent.end.offset].decode()
    if first == [row]:
        fill = inner_header + "{\n" + outer_header + fill_bytes + "\n}"
    else:
        fill = outer_header + "{\n" + inner_header + fill_bytes + "\n}"
    replacement = fill + "\n" + outer_header + "{\n" + _statement(stages[1], raw) + "\n}"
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
        and r.get("kind") == "FOR_STMT"
        and r.get("start") == start
        and r.get("end") == end
        and r.get("code") == raw[start:end].decode()
        for r in description["regions"]
    ):
        raise base.UnsupportedError("No exact source-bound outer replacement region")
    request = validate_request(
        {
            "claim": "Distribute a complete constant matrix fill before same-matrix "
            "diagonal overrides. Each cell retains its final original assignment; "
            "off-diagonal cells receive only the unchanged fill expression. Reorder "
            "the read-free fill row-major under the existing TSVC allocation contract.",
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
            "family": "constant_matrix_fill_then_diagonal_override",
            "source_sha256": digest(source),
            "expression_bytes_unchanged": True,
            "domain": "full256x256; diagonal index0..255",
            "last_write_preserved": True,
            "native_verification_required": True,
            "scope": "Structural proposal only; correctness/SIMD/speed unverified",
        },
    }


def propose(source: str, description: dict) -> dict:
    """Return one source-bound fill control or an explicit unsupported reason."""
    try:
        item = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [item], "unsupported_reason": None}
