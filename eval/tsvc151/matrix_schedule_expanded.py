"""Distribute bounded imperfect nests and orient pure matrix stages row-major.

The existing immutable TSVC allocation contract is required. This structural
proposal preserves expression bytes and each increasing recurrence chain. It
does not establish native correctness, useful SIMD, or measured acceleration.
"""

from __future__ import annotations

from dataclasses import dataclass

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as old
from eval.tsvc151.source_patch_tools import identity, validate_request

VECTORS = frozenset({"a", "b", "c", "d", "e", "x"})


@dataclass(frozen=True)
class _Stage:
    kind: str
    write: str
    reads: frozenset[str]
    replacement: str
    interchanged: bool


def _vector(node, outer):
    node = old._unwrap(node)
    if node.kind.name != "ARRAY_SUBSCRIPT_EXPR":
        raise old.UnsupportedError("Expected a per-outer-index vector access")
    base, index = old._children(node)
    base = old._unwrap(base)
    if (
        base.kind.name != "DECL_REF_EXPR"
        or base.spelling not in VECTORS
        or base.referenced is None
        or base.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
        or old._tokens(index) != [outer]
    ):
        raise old.UnsupportedError("Vector accesses must use a named global at outer index")
    return base.spelling


def _is_matrix(node):
    node = old._unwrap(node)
    return (
        node.kind.name == "ARRAY_SUBSCRIPT_EXPR"
        and old._unwrap(old._children(node)[0]).kind.name == "ARRAY_SUBSCRIPT_EXPR"
    )


def _read(node, outer, row, column, lowers, output):
    if not _is_matrix(node):
        return _vector(node, outer)
    if row is None:
        raise old.UnsupportedError("A vector stage cannot access matrices")
    base, first, second = old._matrix(node)
    if base != output:
        if (first, second) not in (([row], [column]), ([column], [row])):
            raise old.UnsupportedError("Readonly matrix indices must be current/transposed")
        return base
    for index, axis in ((first, row), (second, column)):
        if index == [axis]:
            continue
        if index != [axis, "-", "1"] or lowers[axis] < 1:
            raise old.UnsupportedError("Output dependencies must use valid preceding cells")
    return base


def _expression(node, outer, row, column, lowers, output):
    node = old._unwrap(node)
    if node.kind.name == "ARRAY_SUBSCRIPT_EXPR":
        return {_read(node, outer, row, column, lowers, output)}
    if node.kind.name in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return set()
    if node.kind.name == "BINARY_OPERATOR":
        operator, left, right = old._operator(node)
        if operator in {"+", "-", "*", "/"}:
            return _expression(left, outer, row, column, lowers, output) | _expression(
                right, outer, row, column, lowers, output
            )
    raise old.UnsupportedError("Expressions must be pure unchanged array arithmetic")


def _assignment(node):
    if node.kind.name not in {"BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR"}:
        raise old.UnsupportedError("Each stage must contain one array assignment")
    operator, left, right = old._operator(node)
    if operator not in {"=", "+=", "-=", "*=", "/="}:
        raise old.UnsupportedError("Unsupported assignment operator")
    return operator, left, right


def _statement_bytes(node, raw):
    start, end = node.extent.start.offset, node.extent.end.offset
    # Clang excludes the trailing semicolon from assignment extents.
    cursor = end
    while cursor < len(raw) and raw[cursor : cursor + 1] in b" \t\r\n":
        cursor += 1
    if raw[cursor : cursor + 1] != b";":
        raise old.UnsupportedError("Assignment boundary has no exact trailing semicolon")
    return raw[start : cursor + 1].decode()


def _vector_stage(node, outer, outer_header, raw):
    operator, left, right = _assignment(node)
    output = _vector(left, outer)
    reads = _expression(right, outer, None, None, {}, output)
    if operator != "=":
        reads.add(output)
    statement = _statement_bytes(node, raw)
    return _Stage(
        "vector", output, frozenset(reads), outer_header + "{\n" + statement + "\n}", False
    )


def _matrix_stage(node, outer, outer_lower, outer_header, raw):
    inner, inner_lower, body, inner_header = old._loop(node, raw)
    if inner == outer:
        raise old.UnsupportedError("Nested loop indices must be distinct")
    statements = old._children(body)
    if len(statements) != 1:
        raise old.UnsupportedError("A matrix stage must contain exactly one assignment")
    operator, left, right = _assignment(statements[0])
    output, first, second = old._matrix(left)
    if sorted([first, second]) != sorted([[outer], [inner]]):
        raise old.UnsupportedError("Matrix store must vary bijectively with loop indices")
    row, column = first[0], second[0]
    lowers = {outer: outer_lower, inner: inner_lower}
    reads = _expression(right, outer, row, column, lowers, output)
    if operator != "=":
        reads.add(output)
    # Only schedules change. Keep the original complete assignment/body bytes.
    body_bytes = raw[body.extent.start.offset : body.extent.end.offset].decode()
    interchange = column == outer
    if interchange:
        replacement = inner_header + "{\n" + outer_header + body_bytes + "\n}"
    else:
        replacement = outer_header + "{\n" + inner_header + body_bytes + "\n}"
    return _Stage("matrix", output, frozenset(reads), replacement, interchange)


def _cross_stage_dependencies(stages):
    for index, earlier in enumerate(stages):
        for later in stages[index + 1 :]:
            if earlier.write == later.write:
                raise old.UnsupportedError(
                    "Cross-stage writes to the same base unsupported"
                )
            if later.write in earlier.reads:
                raise old.UnsupportedError("Cross-stage read-before-write hazard")
            if earlier.write in later.reads and not (
                earlier.kind == "vector" and later.kind == "matrix"
            ):
                raise old.UnsupportedError(
                    "Cross-stage dependence lacks a same-column proof"
                )


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise old.UnsupportedError("Description is not bound to this exact source")
    context = split_context(source)
    if context is None:
        raise old.UnsupportedError("The immutable TSVC allocation contract is required")
    if any(token in context[1] for token in ("#", "%:", "\\")):
        raise old.UnsupportedError("Kernel directives and escapes are unsupported")
    tu, function, _ = function_contract(source)
    for diagnostic in tu.diagnostics:
        if (
            diagnostic.severity >= 3
            and diagnostic.location.file
            and diagnostic.location.file.name == function.location.file.name
            and diagnostic.location.offset >= function.extent.start.offset
        ):
            raise old.UnsupportedError("Kernel compiler diagnostic: " + diagnostic.spelling)
    raw = source.encode()
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = old._children(body)
    loops = [node for node in statements if node.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise old.UnsupportedError("Expected one outer loop")
    outer_node = loops[0]
    old._environment(statements, outer_node)
    outer, lower, outer_body, header = old._loop(outer_node, raw)
    children = old._children(outer_body)
    if not 2 <= len(children) <= 4:
        raise old.UnsupportedError("Expected two to four imperfect-nest stages")
    stages = [
        _matrix_stage(node, outer, lower, header, raw)
        if node.kind.name == "FOR_STMT"
        else _vector_stage(node, outer, header, raw)
        for node in children
    ]
    if not any(stage.kind == "matrix" for stage in stages):
        raise old.UnsupportedError("At least one matrix stage is required")
    _cross_stage_dependencies(stages)
    start, end = outer_node.extent.start.offset, outer_node.extent.end.offset
    fields = {
        "source_sha256": digest(source),
        "start": start,
        "end": end,
        "kind": "FOR_STMT",
    }
    region = next(
        (
            r
            for r in description["regions"]
            if r.get("kind") == "FOR_STMT"
            and r.get("start") == start
            and r.get("end") == end
            and r.get("code") == raw[start:end].decode()
            and r.get("region_id") == identity(fields)[:24]
        ),
        None,
    )
    if region is None:
        raise old.UnsupportedError("No exact source-bound outer replacement region")
    request = validate_request(
        {
            "claim": "Distribute pure array stages in original stage order, then orient "
            "each matrix stage with physical columns innermost. Retain all "
            "expressions and increasing recurrence chains; the only supported "
            "cross-stage producer is an earlier same-outer-index vector write.",
            "region_id": region["region_id"],
            "replacement": "\n".join(stage.replacement for stage in stages),
            "headers": [],
            "inputs": [],
        },
        40,
    )
    return {
        "request": request,
        "metadata": {
            "family": "distributed_pure_matrix_stages",
            "stage_count": len(stages),
            "stage_kinds": [s.kind for s in stages],
            "interchanged_stages": [i for i, s in enumerate(stages) if s.interchanged],
            "stage_writes": [s.write for s in stages],
            "stage_reads": [sorted(s.reads) for s in stages],
            "source_sha256": digest(source),
            "expression_bytes_unchanged": True,
            "increasing_recurrence_order_unchanged": True,
            "alias_basis": "existing immutable TSVC named-base allocation contract",
            "native_verification_required": True,
            "scope": "Structural proposal only; correctness/SIMD/speed unverified",
        },
    }


def propose(source: str, description: dict) -> dict:
    """Return one source-derived request, falling back to the old perfect family."""
    previous = old.propose(source, description)
    if previous["supported"]:
        return previous
    try:
        proposal = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
