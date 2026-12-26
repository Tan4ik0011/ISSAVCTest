"""One guarded, elementwise source-loop template for GCC/Clang on x86-64.

The fast path uses local restrict pointers only after proving that every
written byte range is disjoint from every distinct read-only range.  The
original loop is copied verbatim into all fallback paths.  Source discovery
accepts a deliberately small AST subset; it never accepts model-written C++.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import clang.cindex as clang

from .alias_guard import prove_elementwise_alias_ranges
from .checked_transformations import (
    ALIAS_VERSIONING, PlanRejected, TransformationPlan, _array_read,
    _operator_between, _parse, _same_file, _simple_loop, _text, _unwrap, _walk,
)


@dataclass(frozen=True, slots=True)
class _AliasShape:
    destination: str
    sources: tuple[str, ...]
    upper: str
    statement: object
    arrays: tuple[str, ...]


def discover_alias_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    tu = _parse(source, filename)
    raw = source.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    found: list[TransformationPlan] = []
    for loop in _walk(tu.cursor):
        if loop.kind != clang.CursorKind.FOR_STMT or not _same_file(loop, filename):
            continue
        try:
            _single_loop_function(tu.cursor, loop, filename)
            shape = _alias_shape(raw, loop)
        except PlanRejected:
            continue
        found.append(TransformationPlan(
            ALIAS_VERSIONING, digest, loop.extent.start.offset,
            shape.statement.extent.start.offset, shape.sources,
        ))
    return tuple(found)


def alias_replacement(
    source: bytes, root, loop, node_offset: int,
    guarded_sources: tuple[str, ...], filename: str,
) -> tuple[int, int, bytes]:
    if not _same_file(loop, filename):
        raise PlanRejected("source_range", "loop is not in the selected file")
    _single_loop_function(root, loop, filename)
    shape = _alias_shape(source, loop)
    if shape.statement.extent.start.offset != node_offset:
        raise PlanRejected("ambiguous_node", "target assignment is missing or ambiguous")
    if guarded_sources != shape.sources:
        raise PlanRejected("incomplete_alias_guard", "guarded_sources must name every distinct read-only region")
    start, end = loop.extent.start.offset, loop.extent.end.offset
    if start < 0 or end > len(source) or start >= end:
        raise PlanRejected("source_range", "invalid loop byte range")

    original_loop = source[start:end].decode("utf-8")
    names = {array: _fresh_name(source, f"isac_fast_{array}_{start}") for array in shape.arrays}
    fast_loop = _rewrite_refs(source, loop, shape.statement, names)
    destination = shape.destination
    sources = shape.sources
    count = shape.upper
    byte_name = _fresh_name(source, f"isac_bytes_{start}")
    safe_name = _fresh_name(source, f"isac_safe_{start}")
    size_name = _fresh_name(source, f"isac_size_ok_{start}")
    range_name = _fresh_name(source, f"isac_range_ok_{start}")
    address_names = {array: _fresh_name(source, f"isac_addr_{array}_{start}") for array in shape.arrays}

    address_lines = "\n".join(
        f"        const __UINTPTR_TYPE__ {address_names[array]} = "
        f"reinterpret_cast<__UINTPTR_TYPE__>({array});"
        for array in shape.arrays
    )
    range_terms = " &&\n            ".join(
        f"{address_names[array]} <= static_cast<__UINTPTR_TYPE__>(-1) - {byte_name}"
        for array in shape.arrays
    )
    disjoint_terms = " &&\n                ".join(
        f"(({address_names[destination]} + {byte_name} <= {address_names[array]}) || "
        f"({address_names[array]} + {byte_name} <= {address_names[destination]}))"
        for array in sources
    )
    pointer_lines = "\n".join(
        f"        auto* __restrict__ {names[array]} = {array};"
        for array in shape.arrays
    )
    replacement = f"""{{
#if defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__)) && defined(__UINTPTR_TYPE__) && defined(__SIZE_TYPE__)
    /* ISAC_CHECKED_ALIAS_GUARD_V1: byte interval [pointer, pointer + n*sizeof(element)) */
    bool {safe_name} = false;
    const bool {size_name} = ({count} > 0) &&
        (static_cast<__SIZE_TYPE__>({count}) <= static_cast<__SIZE_TYPE__>(-1) / sizeof(*{destination}));
    if ({size_name}) {{
        const __SIZE_TYPE__ {byte_name} = static_cast<__SIZE_TYPE__>({count}) * sizeof(*{destination});
{address_lines}
        const bool {range_name} =
            {range_terms};
        {safe_name} = {range_name} &&
            {disjoint_terms};
    }}
    if ({safe_name}) {{
        /* ISAC_CHECKED_ALIAS_FAST_PATH */
{pointer_lines}
#if defined(__clang__)
#pragma clang loop vectorize(enable)
#else
#pragma GCC ivdep
#endif
{_indent(fast_loop, 8)}
    }} else {{
        /* ISAC_CHECKED_ALIAS_FALLBACK_PATH */
{original_loop}
    }}
#else
    /* ISAC_CHECKED_ALIAS_FALLBACK_PATH */
{original_loop}
#endif
}}"""
    return start, end, replacement.encode("utf-8")


def _alias_shape(source: bytes, loop) -> _AliasShape:
    induction_usr = _simple_loop(source, loop)
    init, condition, _increment, body = list(loop.get_children())
    induction = list(init.get_children())[0]
    if induction.type.kind != clang.TypeKind.INT or _text(source, list(induction.get_children())[0]) != "0":
        raise PlanRejected("loop_shape", "alias versioning requires int i = 0")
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
        raise PlanRejected("loop_shape", "alias versioning requires i < int_parameter")
    statements = list(body.get_children())
    if body.kind != clang.CursorKind.COMPOUND_STMT or len(statements) != 1:
        raise PlanRejected("loop_shape", "loop body must have exactly one assignment")
    statement = statements[0]
    children = list(statement.get_children())
    if (
        statement.kind != clang.CursorKind.BINARY_OPERATOR
        or len(children) != 2
        or _operator_between(source, statement, children[0], children[1]) != "="
    ):
        raise PlanRejected("loop_shape", "loop body must have one plain assignment")
    lhs, rhs = children
    destination = _array_param(lhs, induction_usr)
    if destination is None:
        raise PlanRejected("memory_shape", "destination must be pointer[i]")
    if _unwrap(lhs).type.is_const_qualified():
        raise PlanRejected("memory_shape", "destination is const")
    reads = _pure_reads(source, rhs, induction_usr)
    if not reads:
        raise PlanRejected("memory_shape", "right side must read at least one array")
    dtype = _unwrap(lhs).type.get_canonical()
    for access in _walk(rhs):
        if access.kind == clang.CursorKind.ARRAY_SUBSCRIPT_EXPR:
            if access.type.get_canonical().kind != dtype.kind or access.type.get_size() != dtype.get_size():
                raise PlanRejected("type_mismatch", "all accessed elements must have one scalar type")
    sources = tuple(sorted(set(reads) - {destination}))
    if not sources:
        raise PlanRejected("memory_shape", "no distinct source pointer needs an alias guard")
    arrays = (destination, *sources)
    proof = prove_elementwise_alias_ranges(
        destination=destination,
        reads=((name, 0) for name in reads),
        lower="0", upper=upper.spelling,
        pointer_types={name: dtype.spelling for name in arrays},
    )
    if proof is None or tuple(item.array for item in proof.sources) != sources:
        raise PlanRejected("range_proof", "elementwise byte ranges could not be established")
    return _AliasShape(destination, sources, upper.spelling, statement, arrays)


def _single_loop_function(root, loop, filename: str):
    """Exclude pointer reassignment and scalar-address escape outside the loop."""
    matches = []
    for function in _walk(root):
        if function.kind != clang.CursorKind.FUNCTION_DECL or not _same_file(function, filename):
            continue
        bodies = [child for child in function.get_children()
                  if child.kind == clang.CursorKind.COMPOUND_STMT]
        if len(bodies) != 1:
            continue
        statements = list(bodies[0].get_children())
        if (
            len(statements) == 1
            and statements[0].kind == clang.CursorKind.FOR_STMT
            and statements[0].extent.start.offset == loop.extent.start.offset
            and statements[0].extent.end.offset == loop.extent.end.offset
        ):
            matches.append(function)
    if len(matches) != 1:
        raise PlanRejected("function_shape", "target function must contain only this loop")
    return matches[0]


def _array_param(node, induction_usr: str) -> str | None:
    node = _unwrap(node)
    if not _array_read(node, induction_usr):
        return None
    base = _unwrap(list(node.get_children())[0])
    return base.referenced.spelling


def _pure_reads(source: bytes, node, induction_usr: str) -> tuple[str, ...]:
    node = _unwrap(node)
    if node.kind == clang.CursorKind.PAREN_EXPR:
        children = list(node.get_children())
        if len(children) != 1:
            raise PlanRejected("side_effects", "unsupported parenthesized expression")
        return _pure_reads(source, children[0], induction_usr)
    if node.kind == clang.CursorKind.ARRAY_SUBSCRIPT_EXPR:
        name = _array_param(node, induction_usr)
        if name is None:
            raise PlanRejected("memory_shape", "non-elementwise or volatile array read")
        return (name,)
    if node.kind in {clang.CursorKind.INTEGER_LITERAL, clang.CursorKind.FLOATING_LITERAL}:
        return ()
    if node.kind == clang.CursorKind.DECL_REF_EXPR:
        ref = node.referenced
        if (
            ref is None or ref.kind != clang.CursorKind.PARM_DECL
            or ref.type.kind not in {clang.TypeKind.FLOAT, clang.TypeKind.DOUBLE, clang.TypeKind.INT}
            or ref.type.is_volatile_qualified()
        ):
            raise PlanRejected("side_effects", "scalar RHS reference is not an immutable value parameter")
        return ()
    if node.kind == clang.CursorKind.UNARY_OPERATOR:
        children = list(node.get_children())
        if len(children) != 1 or _text(source, node)[:1] not in {"+", "-"}:
            raise PlanRejected("side_effects", "unsupported unary operator")
        return _pure_reads(source, children[0], induction_usr)
    if node.kind == clang.CursorKind.BINARY_OPERATOR:
        children = list(node.get_children())
        if len(children) != 2 or _operator_between(source, node, children[0], children[1]) not in {"+", "-", "*"}:
            raise PlanRejected("side_effects", "unsupported binary operator")
        return _pure_reads(source, children[0], induction_usr) + _pure_reads(source, children[1], induction_usr)
    raise PlanRejected("side_effects", "RHS contains a call, cast, write, or unsupported expression")


def _rewrite_refs(source: bytes, loop, statement, names: dict[str, str]) -> str:
    start, end = loop.extent.start.offset, loop.extent.end.offset
    changed = bytearray(source[start:end])
    edits: list[tuple[int, int, bytes]] = []
    for node in _walk(statement):
        if node.kind != clang.CursorKind.DECL_REF_EXPR or node.referenced is None:
            continue
        if node.referenced.kind != clang.CursorKind.PARM_DECL or node.referenced.spelling not in names:
            continue
        begin, finish = node.extent.start.offset, node.extent.end.offset
        if not start <= begin < finish <= end or source[begin:finish] != node.spelling.encode("utf-8"):
            raise PlanRejected("source_range", "pointer reference has an unstable source range")
        edits.append((begin - start, finish - start, names[node.spelling].encode("ascii")))
    if not edits:
        raise PlanRejected("source_range", "no pointer references were found")
    for begin, finish, value in sorted(edits, reverse=True):
        changed[begin:finish] = value
    return changed.decode("utf-8")


def _fresh_name(source: bytes, stem: str) -> str:
    candidate = stem
    suffix = 0
    while re.search(rb"\b" + re.escape(candidate.encode("ascii")) + rb"\b", source):
        suffix += 1
        candidate = f"{stem}_{suffix}"
    return candidate


def _indent(value: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line if line else line for line in value.splitlines())
