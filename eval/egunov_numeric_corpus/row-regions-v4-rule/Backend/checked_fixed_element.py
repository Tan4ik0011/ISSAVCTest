"""Checked split of ``a[i] = a[k] + b[i]`` at the write to ``a[k]``.

This deliberately recognizes one small AST shape.  A runtime pointer-range
check sends overlapping pointers through the original scalar loop.  The
generated fast path uses local restrict pointers only after that check.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import clang.cindex as clang

from .checked_alias_versioning import _array_param, _fresh_name, _single_loop_function
from .checked_transformations import (
    SPLIT_FIXED_ELEMENT, PlanRejected, TransformationPlan, _operator_between,
    _parse, _same_file, _simple_loop, _text, _unwrap, _walk,
)


@dataclass(frozen=True, slots=True)
class _FixedShape:
    destination: str
    source: str | None
    upper: str
    fixed_index: str
    fixed_read_offset: int


def discover_fixed_element_plans(
    source: str, *, filename: str = "input.cpp",
) -> tuple[TransformationPlan, ...]:
    unit = _parse(source, filename)
    raw = source.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    found = []
    for loop in _walk(unit.cursor):
        if loop.kind != clang.CursorKind.FOR_STMT or not _same_file(loop, filename):
            continue
        try:
            shape = _shape(raw, unit.cursor, loop, filename)
        except PlanRejected:
            continue
        found.append(TransformationPlan(
            SPLIT_FIXED_ELEMENT, digest, loop.extent.start.offset,
            shape.fixed_read_offset,
        ))
    return tuple(found)


def fixed_element_replacement(
    source: bytes, root, loop, node_offset: int, filename: str,
) -> tuple[int, int, bytes]:
    shape = _shape(source, root, loop, filename)
    if node_offset != shape.fixed_read_offset:
        raise PlanRejected("ambiguous_node", "fixed-element read is missing or ambiguous")
    start, end = loop.extent.start.offset, loop.extent.end.offset
    if start < 0 or start >= end or end > len(source):
        raise PlanRejected("source_range", "invalid loop byte range")
    original = source[start:end].decode("utf-8")
    line_start = source.rfind(b"\n", 0, start) + 1
    leading = source[line_start:start].decode("utf-8")
    base_indent = leading if leading.isspace() else ""
    a, b, n, k = shape.destination, shape.source, shape.upper, shape.fixed_index
    stem = f"isac_fixed_{start}"
    names = {part: _fresh_name(source, f"{stem}_{part}") for part in (
        "k", "fast_a", "fast_b", "before", "after",
    )}
    fk = names["k"]
    fa, fb, before, after = (names[part] for part in (
        "fast_a", "fast_b", "before", "after",
    ))
    ready = _fresh_name(source, f"{stem}_fast")
    if b is None:
        disjoint = None
        source_pointer = None
        prefix_value = before
        pivot_value = before
        suffix_value = after
    else:
        # For overlapping defined ranges, the pointers address elements of
        # the same array, whose relational order is specified by C++.  For
        # unrelated arrays the comparison result may be unspecified, but
        # either branch is safe because those ranges are already disjoint.
        disjoint = f"        {ready} = {a} + {n} <= {b} || {b} + {n} <= {a};"
        source_pointer = f"auto* __restrict__ {fb} = {b};"
        prefix_value = f"{before} + {fb}[i]"
        pivot_value = f"{before} + {fb}[{fk}]"
        suffix_value = f"{after} + {fb}[i]"
    # The readiness condition guards the fixed read and pointer endpoints. Invalid
    # bounds, empty loops and overlapping pointers execute the original loop.
    lines = [
        "{",
        f"    const int {fk} = {k};",
        f"    bool {ready} = {n} > 0 && {fk} >= 0 && {fk} < {n};",
    ]
    if disjoint is not None:
        lines.extend([f"    if ({ready}) {{", disjoint, "    }"])
    lines.extend([
        f"    if ({ready}) {{",
        "        /* ISAC_FIXED_FAST_PATH */",
        f"        auto* __restrict__ {fa} = {a};",
    ])
    if source_pointer is not None:
        lines.append(f"        {source_pointer}")
    lines.extend([
        f"        const auto {before} = {fa}[{fk}];",
        "        /* ISAC_FIXED_PREFIX */",
        f"        for (int i = 0; i < {fk}; ++i) {{",
        f"            {fa}[i] = {prefix_value};",
        "        }",
        f"        {fa}[{fk}] = {pivot_value};",
        f"        const auto {after} = {fa}[{fk}];",
        "        /* ISAC_FIXED_SUFFIX */",
        f"        for (int i = {fk} + 1; i < {n}; ++i) {{",
        f"            {fa}[i] = {suffix_value};",
        "        }",
        "    } else {",
        "        /* ISAC_FIXED_FALLBACK */",
    ])
    for number, line in enumerate(original.splitlines()):
        normalized = line if number == 0 else line.removeprefix(base_indent)
        lines.append("        " + normalized)
    lines.append("    }")
    # _single_loop_function proves that the loop is the function body's only
    # statement, so the replacement can live directly in that body.
    lines = [line.removeprefix("    ") for line in lines[1:]]
    newline = "\r\n" if b"\r\n" in source else "\n"
    replacement = newline.join([lines[0], *(base_indent + line for line in lines[1:])])
    return start, end, replacement.encode("utf-8")


def _shape(source: bytes, root, loop, filename: str) -> _FixedShape:
    _single_loop_function(root, loop, filename)
    induction_usr = _simple_loop(source, loop)
    init, condition, _increment, body = list(loop.get_children())
    induction = list(init.get_children())[0]
    if induction.type.kind != clang.TypeKind.INT or _text(source, list(induction.get_children())[0]) != "0":
        raise PlanRejected("loop_shape", "requires int i = 0")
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
        raise PlanRejected("loop_shape", "requires i < int_parameter")
    statements = list(body.get_children())
    if body.kind != clang.CursorKind.COMPOUND_STMT or len(statements) != 1:
        raise PlanRejected("loop_shape", "requires one assignment in a braced loop")
    statement = statements[0]
    operands = list(statement.get_children())
    if (
        statement.kind != clang.CursorKind.BINARY_OPERATOR
        or len(operands) != 2
        or _operator_between(source, statement, operands[0], operands[1]) != "="
    ):
        raise PlanRejected("loop_shape", "requires one plain assignment")
    lhs, rhs = operands
    destination = _array_param(lhs, induction_usr)
    if destination is None or _unwrap(lhs).type.is_const_qualified():
        raise PlanRejected("memory_shape", "destination must be writable pointer[i]")
    expression = _unwrap(rhs)
    sequential = None
    sequential_source = None
    if expression.kind == clang.CursorKind.ARRAY_SUBSCRIPT_EXPR:
        fixed = expression
    else:
        terms = list(expression.get_children())
        if (
            expression.kind != clang.CursorKind.BINARY_OPERATOR or len(terms) != 2
            or _operator_between(source, expression, terms[0], terms[1]) != "+"
        ):
            raise PlanRejected("expression_shape", "requires a[k] or a[k] + b[i]")
        fixed, sequential = map(_unwrap, terms)
        sequential_source = _array_param(sequential, induction_usr)
        if sequential_source is None or sequential_source == destination:
            raise PlanRejected("memory_shape", "requires a distinct pointer b[i]")
    fixed_children = list(fixed.get_children())
    if fixed.kind != clang.CursorKind.ARRAY_SUBSCRIPT_EXPR or len(fixed_children) != 2:
        raise PlanRejected("memory_shape", "requires fixed-element read a[k]")
    base, index = map(_unwrap, fixed_children)
    if (
        base.kind != clang.CursorKind.DECL_REF_EXPR or base.referenced is None
        or base.referenced.kind != clang.CursorKind.PARM_DECL
        or base.referenced.spelling != destination
        or fixed.type.is_volatile_qualified()
    ):
        raise PlanRejected("memory_shape", "fixed read must use destination pointer")
    dtype = _unwrap(lhs).type.get_canonical()
    if dtype.kind not in {clang.TypeKind.FLOAT, clang.TypeKind.DOUBLE, clang.TypeKind.INT}:
        raise PlanRejected("type_mismatch", "supported element types are float, double and int")
    reads = (fixed,) if sequential is None else (fixed, sequential)
    if any(_unwrap(node).type.get_canonical().kind != dtype.kind for node in reads):
        raise PlanRejected("type_mismatch", "all arrays must have the same element type")
    k = _index(source, index, upper.spelling)
    return _FixedShape(destination, sequential_source, upper.spelling, k, fixed.extent.start.offset)


def _index(source: bytes, index, upper: str) -> str:
    raw = _text(source, index)
    compact = re.sub(r"\s+", "", raw)
    if (re.fullmatch(r"(?:0|[1-9][0-9]*)", compact)
            and index.kind == clang.CursorKind.INTEGER_LITERAL
            and len(compact) <= 10
            and int(compact) <= 2_147_483_647):
        return raw
    if compact == f"{upper}/2" and index.kind == clang.CursorKind.BINARY_OPERATOR:
        parts = list(index.get_children())
        if len(parts) == 2 and _operator_between(source, index, parts[0], parts[1]) == "/":
            left, right = map(_unwrap, parts)
            if (left.kind == clang.CursorKind.DECL_REF_EXPR
                    and left.referenced is not None
                    and left.referenced.kind == clang.CursorKind.PARM_DECL
                    and left.referenced.spelling == upper
                    and right.kind == clang.CursorKind.INTEGER_LITERAL
                    and _text(source, right) == "2"):
                return raw
    raise PlanRejected("fixed_index", "fixed index must be a literal or n/2")
