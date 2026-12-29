"""Guarded extraction of a pure integer loop-invariant expression.

Evaluation remains conditional on entering the loop, so an empty loop does
not acquire a new potentially overflowing computation.  The accepted body
has one assignment and no calls or writes to scalar parameters.
"""

from __future__ import annotations

import hashlib

import clang.cindex as clang

from .checked_alias_versioning import (
    _array_param, _fresh_name, _pure_reads, _single_loop_function,
)
from .checked_transformations import (
    INVARIANT_HOIST, PlanRejected, TransformationPlan, _operator_between,
    _parse, _same_file, _simple_loop, _text, _unwrap, _walk,
)


_INTEGER_KINDS = {
    clang.TypeKind.INT, clang.TypeKind.UINT,
    clang.TypeKind.LONG, clang.TypeKind.ULONG,
    clang.TypeKind.LONGLONG, clang.TypeKind.ULONGLONG,
}


def discover_hoist_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    tu = _parse(source, filename)
    raw = source.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    found: list[TransformationPlan] = []
    for loop in _walk(tu.cursor):
        if loop.kind != clang.CursorKind.FOR_STMT or not _same_file(loop, filename):
            continue
        try:
            upper, rhs = _hoist_loop_shape(raw, tu.cursor, loop, filename)
        except PlanRejected:
            continue
        for node in _walk(rhs):
            if _invariant_binary(raw, node):
                found.append(TransformationPlan(
                    INVARIANT_HOIST, digest,
                    loop.extent.start.offset, node.extent.start.offset,
                ))
    return tuple(found)


def hoist_replacement(
    source: bytes, root, loop, node_offset: int, filename: str,
) -> tuple[int, int, bytes]:
    upper, rhs = _hoist_loop_shape(source, root, loop, filename)
    matches = [node for node in _walk(rhs)
               if node.extent.start.offset == node_offset and _invariant_binary(source, node)]
    if len(matches) != 1:
        raise PlanRejected("ambiguous_node", "invariant expression is missing or ambiguous")
    node = matches[0]
    start, end = loop.extent.start.offset, loop.extent.end.offset
    expr_start, expr_end = node.extent.start.offset, node.extent.end.offset
    if not start <= expr_start < expr_end <= end:
        raise PlanRejected("source_range", "invariant expression is outside the loop")
    original = source[start:end].decode("utf-8")
    temp = _fresh_name(source, f"isac_invariant_{start}_{expr_start}")
    fast = (source[start:expr_start] + temp.encode("ascii") + source[expr_end:end]).decode("utf-8")
    expression = _text(source, node)
    replacement = f"""{{
    if ({upper} > 0) {{
        const auto {temp} = ({expression});
{fast}
    }} else {{
{original}
    }}
}}"""
    return start, end, replacement.encode("utf-8")


def _hoist_loop_shape(source: bytes, root, loop, filename: str):
    _single_loop_function(root, loop, filename)
    induction_usr = _simple_loop(source, loop)
    init, condition, _increment, body = list(loop.get_children())
    induction = list(init.get_children())[0]
    if induction.type.kind != clang.TypeKind.INT or _text(source, list(induction.get_children())[0]) != "0":
        raise PlanRejected("loop_shape", "hoisting requires int i = 0")
    left, right = list(condition.get_children())
    upper = _unwrap(right)
    if (
        _operator_between(source, condition, left, right) != "<"
        or upper.kind != clang.CursorKind.DECL_REF_EXPR
        or upper.referenced is None
        or upper.referenced.kind != clang.CursorKind.PARM_DECL
        or upper.referenced.type.kind != clang.TypeKind.INT
        or upper.referenced.type.is_volatile_qualified()
        or _text(source, upper) != upper.spelling
    ):
        raise PlanRejected("loop_shape", "hoisting requires i < int_parameter")
    statements = list(body.get_children())
    if body.kind != clang.CursorKind.COMPOUND_STMT or len(statements) != 1:
        raise PlanRejected("loop_shape", "loop body must have exactly one assignment")
    statement = statements[0]
    operands = list(statement.get_children())
    if (
        statement.kind != clang.CursorKind.BINARY_OPERATOR
        or len(operands) != 2
        or _operator_between(source, statement, operands[0], operands[1]) != "="
        or _array_param(operands[0], induction_usr) is None
    ):
        raise PlanRejected("loop_shape", "loop body must assign one array element")
    rhs = operands[1]
    _pure_reads(source, rhs, induction_usr)
    return upper.spelling, rhs


def _invariant_binary(source: bytes, node) -> bool:
    if node.kind != clang.CursorKind.BINARY_OPERATOR or node.type.kind not in _INTEGER_KINDS:
        return False
    operands = list(node.get_children())
    if len(operands) != 2 or _operator_between(source, node, operands[0], operands[1]) not in {"+", "-", "*"}:
        return False
    for operand in operands:
        ref = _unwrap(operand)
        if (
            ref.kind != clang.CursorKind.DECL_REF_EXPR
            or ref.referenced is None
            or ref.referenced.kind != clang.CursorKind.PARM_DECL
            or ref.referenced.type.kind != node.type.kind
            or ref.referenced.type.is_volatile_qualified()
            or _text(source, ref) != ref.spelling
        ):
            return False
    return True
