"""Bounded source-derived schedule control; proposals still need native verification.

Only a rectangular perfect nest with one matrix assignment is supported. Cells
are independent or have one increasing row recurrence, which remains increasing
after interchange under the immutable TSVC named-allocation contract.
This is neither a general interchange prover nor evidence of emitted SIMD/speed.
"""

from __future__ import annotations

import re

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151.source_patch_tools import identity, validate_request

MATRICES = frozenset({"aa", "bb", "cc", "tt"})
WRAPPERS = frozenset({"UNEXPOSED_EXPR", "PAREN_EXPR"})


class UnsupportedError(ValueError):
    """Source lies outside this deliberately small structural family."""


def _children(node):
    return list(node.get_children())


def _tokens(node):
    return [t.spelling for t in node.get_tokens() if t.kind.name != "COMMENT"]


def _unwrap(node):
    while node.kind.name in WRAPPERS:
        children = _children(node)
        if len(children) != 1:
            raise UnsupportedError("Ambiguous expression wrapper")
        node = children[0]
    return node


def _operator(node):
    children = _children(node)
    if len(children) != 2:
        raise UnsupportedError("Expected a binary expression")
    left, right = children
    tokens = [
        t.spelling
        for t in node.get_tokens()
        if left.extent.end.offset <= t.extent.start.offset < right.extent.start.offset
        and t.kind.name != "COMMENT"
    ]
    if len(tokens) != 1:
        raise UnsupportedError("Ambiguous binary operator")
    return tokens[0], left, right


def _loop(node, raw):
    children = _children(node)
    if len(children) != 4 or [c.kind.name for c in children] != [
        "DECL_STMT",
        "BINARY_OPERATOR",
        "UNARY_OPERATOR",
        "COMPOUND_STMT",
    ]:
        raise UnsupportedError("Only braced counted loops with local integer indices")
    declarations = _children(children[0])
    if len(declarations) != 1 or declarations[0].type.spelling != "int":
        raise UnsupportedError("Loop index must be one scoped int declaration")
    variable = declarations[0].spelling
    body = children[-1]
    tokens = []
    for token in node.get_tokens():
        if token.extent.start.offset >= body.extent.start.offset:
            break
        if token.kind.name != "COMMENT":
            tokens.append(token.spelling)
    text = " ".join(tokens)
    name = re.escape(variable)
    match = re.fullmatch(
        rf"for \( int {name} = ([0-9]+) ; {name} < (LEN_2D|[0-9]+) ; "
        rf"(?:\+\+ {name}|{name} \+\+) \)",
        text,
    )
    if not match:
        raise UnsupportedError("Bounds must be rectangular constants and step must be +1")
    if match[2] == "LEN_2D":
        _, _, bound = _operator(children[1])
        bound = _unwrap(bound)
        declaration = bound.referenced
        if (
            bound.kind.name != "DECL_REF_EXPR"
            or declaration is None
            or declaration.semantic_parent.kind.name != "TRANSLATION_UNIT"
            or declaration.spelling != "LEN_2D"
        ):
            raise UnsupportedError("LEN_2D must resolve to the immutable global extent")
    lower = int(match[1])
    upper = 256 if match[2] == "LEN_2D" else int(match[2])
    if not 0 <= lower < upper <= 256:
        raise UnsupportedError("Loop bounds must remain within the fixed matrix extent")
    header = raw[node.extent.start.offset : body.extent.start.offset].decode()
    return variable, lower, body, header


def _matrix(node):
    node = _unwrap(node)
    if node.kind.name != "ARRAY_SUBSCRIPT_EXPR":
        raise UnsupportedError("Expected a two-dimensional matrix access")
    first, column_index = _children(node)
    first = _unwrap(first)
    if first.kind.name != "ARRAY_SUBSCRIPT_EXPR":
        raise UnsupportedError("Expected exactly two matrix dimensions")
    base, row_index = _children(first)
    base = _unwrap(base)
    if base.kind.name != "DECL_REF_EXPR" or base.spelling not in MATRICES:
        raise UnsupportedError("Only existing disjoint named matrix bases are supported")
    if (
        base.referenced is None
        or base.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
    ):
        raise UnsupportedError("Matrix bases must resolve to immutable environment globals")
    return base.spelling, _tokens(row_index), _tokens(column_index)


def _access(node, row, column, output):
    base, first, second = _matrix(node)
    previous = first == [row, "-", "1"] and second == [column]
    current = first == [row] and second == [column]
    transpose = first == [column] and second == [row]
    if base == output:
        if not (current or previous):
            raise UnsupportedError(
                "Output reads must stay in the current independent column"
            )
    elif not (current or transpose):
        raise UnsupportedError(
            "Read-only matrices may use current or transposed cells only"
        )
    return int(previous)


def _expression(node, row, column, output):
    node = _unwrap(node)
    kind = node.kind.name
    if kind == "ARRAY_SUBSCRIPT_EXPR":
        return _access(node, row, column, output)
    if kind in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return 0
    if kind == "BINARY_OPERATOR":
        operator, left, right = _operator(node)
        if operator not in {"+", "-", "*", "/"}:
            raise UnsupportedError(
                "Only unchanged pure arithmetic expressions are supported"
            )
        return _expression(left, row, column, output) + _expression(
            right, row, column, output
        )
    raise UnsupportedError(
        "Calls, scalar references, casts and side effects are unsupported"
    )


def _constant(node):
    return _unwrap(node).kind.name in {"INTEGER_LITERAL", "FLOATING_LITERAL"}


def _environment(statements, outer):
    """Exclude pointer rebinding or scalar/control effects elsewhere in the kernel."""
    for statement in statements:
        if statement == outer:
            continue
        children = _children(statement)
        if (
            statement.kind.name == "RETURN_STMT"
            and len(children) == 1
            and _constant(children[0])
        ):
            continue
        if statement.kind.name == "BINARY_OPERATOR":
            operator, left, right = _operator(statement)
            left = _unwrap(left)
            if (
                operator == "="
                and left.kind.name == "DECL_REF_EXPR"
                and left.spelling == "tsvc_observed_scalar"
                and _constant(right)
            ):
                continue
        raise UnsupportedError("Kernel has effects outside the proposed perfect nest")


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise UnsupportedError("Description is not bound to this exact source")
    context = split_context(source)
    if not context:
        raise UnsupportedError("The immutable TSVC named-allocation contract is required")
    if any(token in context[1] for token in ("#", "%:", "\\")):
        raise UnsupportedError("Kernel preprocessor directives and escapes are unsupported")
    tu, function, _ = function_contract(source)
    for diagnostic in tu.diagnostics:
        if (
            diagnostic.severity >= 3
            and diagnostic.location.file
            and diagnostic.location.file.name == function.location.file.name
            and diagnostic.location.offset >= function.extent.start.offset
        ):
            raise UnsupportedError(
                "Kernel has compiler diagnostics: " + diagnostic.spelling
            )
    raw = source.encode()
    function_body = next(
        c for c in function.get_children() if c.kind.name == "COMPOUND_STMT"
    )
    statements = _children(function_body)
    loops = [s for s in statements if s.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise UnsupportedError("Expected one top-level rectangular perfect nest")
    outer = loops[0]
    _environment(statements, outer)
    outer_variable, outer_lower, outer_body, outer_header = _loop(outer, raw)
    inner_statements = _children(outer_body)
    if len(inner_statements) != 1 or inner_statements[0].kind.name != "FOR_STMT":
        raise UnsupportedError("Outer body must contain exactly one inner loop")
    inner = inner_statements[0]
    inner_variable, inner_lower, body, inner_header = _loop(inner, raw)
    if inner_variable == outer_variable:
        raise UnsupportedError("Distinct loop indices are required")
    assignments = _children(body)
    if len(assignments) != 1 or assignments[0].kind.name != "BINARY_OPERATOR":
        raise UnsupportedError("Inner body must contain exactly one matrix assignment")
    operator, left, right = _operator(assignments[0])
    if operator != "=":
        raise UnsupportedError("Only a simple matrix assignment is supported")
    output, first, second = _matrix(left)
    if sorted([first, second]) != sorted([[outer_variable], [inner_variable]]):
        raise UnsupportedError("The store must vary bijectively with both loop indices")
    row, column = first[0], second[0]
    recurrence = _expression(right, row, column, output)
    lower = outer_lower if row == outer_variable else inner_lower
    if recurrence and lower < 1:
        raise UnsupportedError("The row recurrence requires a valid preceding row")
    start, end = outer.extent.start.offset, outer.extent.end.offset
    region = next(
        (
            r
            for r in description["regions"]
            if r.get("kind") == "FOR_STMT"
            and r.get("start") == start
            and r.get("end") == end
            and r.get("code") == raw[start:end].decode()
        ),
        None,
    )
    if region is None:
        raise UnsupportedError("No exact source-bound replacement region for this nest")
    fields = {
        "source_sha256": digest(source),
        "start": start,
        "end": end,
        "kind": "FOR_STMT",
    }
    if region["region_id"] != identity(fields)[:24]:
        raise UnsupportedError("Replacement region identity is not source-bound")
    body_bytes = raw[body.extent.start.offset : body.extent.end.offset]
    replacement = inner_header + "{\n" + outer_header + body_bytes.decode() + "\n}"
    request = validate_request(
        {
            "claim": "Interchange a rectangular perfect nest with independent cells "
            "or columns under "
            "the existing TSVC named-buffer disjointness contract. Keep each column's "
            "increasing row recurrence and every floating-point expression unchanged.",
            "region_id": region["region_id"],
            "replacement": replacement,
            "headers": [],
            "inputs": [],
        },
        40,
    )
    return {
        "request": request,
        "metadata": {
            "family": (
                "rectangular_independent_column_recurrence"
                if recurrence
                else "rectangular_independent_cells"
            ),
            "source_sha256": digest(source),
            "body_bytes_unchanged": True,
            "headers_unchanged": True,
            "per_column_row_order_unchanged": True,
            "alias_basis": "existing immutable TSVC named-base allocation contract",
            "native_verification_required": True,
            "scope": "structural proposal only; native correctness/SIMD/speed unverified",
        },
    }


def propose(source: str, description: dict) -> dict:
    """Return one normalized hypothesis request or an explicit unsupported reason.

    ``description`` is the source-bound result of RepairPatchTools.describe_source.
    Its region metadata and the actual AST are checked again before proposing.
    No candidate compilation, execution, model call or benchmark is performed.
    """
    try:
        proposal = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
