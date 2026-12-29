"""Eliminate one proven affine flat-buffer counter before matrix interchange."""

from __future__ import annotations

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.source_patch_tools import identity, validate_request


def _increment(node):
    children = base._children(node)
    if node.kind.name != "UNARY_OPERATOR" or len(children) != 1:
        raise base.UnsupportedError("Require one unconditional counter increment")
    ref = base._unwrap(children[0])
    if (
        ref.kind.name != "DECL_REF_EXPR"
        or ref.referenced is None
        or base._tokens(node) not in (["++", ref.spelling], [ref.spelling, "++"])
    ):
        raise base.UnsupportedError("Require one plain +1 counter increment")
    return ref.referenced


def _upper(loop):
    _, _, upper = base._operator(base._children(loop)[1])
    tokens = base._tokens(upper)
    return 256 if tokens == ["LEN_2D"] else int(tokens[0])


def _reads(node, row, column, output, counter, replacements):
    node = base._unwrap(node)
    if node.kind.name in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return
    if node.kind.name == "BINARY_OPERATOR":
        op, left, right = base._operator(node)
        if op not in {"+", "-", "*", "/"}:
            raise base.UnsupportedError("Only unchanged pure arithmetic is supported")
        _reads(left, row, column, output, counter, replacements)
        _reads(right, row, column, output, counter, replacements)
        return
    if node.kind.name != "ARRAY_SUBSCRIPT_EXPR":
        raise base.UnsupportedError("Unknown scalar reference or effect")
    first, index = base._children(node)
    first = base._unwrap(first)
    if first.kind.name == "ARRAY_SUBSCRIPT_EXPR":
        base._access(node, row, column, output)
        return
    if (
        first.kind.name != "DECL_REF_EXPR"
        or first.spelling != "flat_2d_array"
        or first.referenced is None
        or first.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
    ):
        raise base.UnsupportedError("Require the existing disjoint flat matrix buffer")
    op, ref, one = base._operator(base._unwrap(index))
    ref = base._unwrap(ref)
    if (
        op != "-"
        or base._tokens(one) != ["1"]
        or ref.kind.name != "DECL_REF_EXPR"
        or ref.referenced != counter
    ):
        raise base.UnsupportedError("Flat reads must use exactly this counter minus one")
    replacements.append((index.extent.start.offset, index.extent.end.offset))


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise base.UnsupportedError("Description is not source bound")
    context = split_context(source)
    if not context or any(t in context[1] for t in ("#", "%:", "\\")):
        raise base.UnsupportedError("Require unchanged TSVC context, no directives")
    tu, function, _ = function_contract(source)
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == function.location.file.name
        and d.location.offset >= function.extent.start.offset
        for d in tu.diagnostics
    ):
        raise base.UnsupportedError("Kernel has compiler diagnostics")
    raw = source.encode()
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    loops = [s for s in statements if s.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise base.UnsupportedError("Require one counted matrix nest")
    outer = loops[0]
    column, column_lower, outer_body, outer_header = base._loop(outer, raw)
    stages = base._children(outer_body)
    if len(stages) != 2 or stages[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Require an inner loop then the padding increment")
    counter = _increment(stages[1])
    row, row_lower, inner_body, inner_header = base._loop(stages[0], raw)
    if row == column or counter.spelling in {row, column} or counter.type.spelling != "int":
        raise base.UnsupportedError("Indices and local int counter must be distinct")
    inner_stages = base._children(inner_body)
    if len(inner_stages) != 2 or _increment(inner_stages[1]) != counter:
        raise base.UnsupportedError("Require matrix store then the same counter increment")
    op, left, right = base._operator(inner_stages[0])
    if op != "=":
        raise base.UnsupportedError("Require a simple matrix store")
    output, first, second = base._matrix(left)
    if first != [row] or second != [column] or row_lower < 1:
        raise base.UnsupportedError("Require a bijective store and valid preceding row")
    declarations = [
        s
        for s in statements
        if s.kind.name == "DECL_STMT" and base._children(s) == [counter]
    ]
    if len(declarations) != 1 or base._children(counter):
        raise base.UnsupportedError("Require a single separate local counter declaration")
    initializers = []
    for statement in statements:
        if statement.kind.name != "BINARY_OPERATOR":
            continue
        assign, ref, value = base._operator(statement)
        ref = base._unwrap(ref)
        if ref.kind.name == "DECL_REF_EXPR" and ref.referenced == counter:
            tokens = base._tokens(value)
            if assign != "=" or len(tokens) != 1 or not tokens[0].isdigit():
                raise base.UnsupportedError("Counter initialization must be an int literal")
            initializers.append((statement, int(tokens[0])))
    if len(initializers) != 1:
        raise base.UnsupportedError("Require exactly one counter initialization")
    initial_node, initial = initializers[0]
    if not (
        declarations[0].extent.start.offset
        < initial_node.extent.start.offset
        < outer.extent.start.offset
    ):
        raise base.UnsupportedError("Counter declaration/initialization must precede nest")
    base._environment(
        [s for s in statements if s not in (declarations[0], initial_node)], outer
    )
    accesses = []
    _reads(right, row, column, output, counter, accesses)
    if not accesses:
        raise base.UnsupportedError("Require a flat counter-indexed read")
    rows = _upper(stages[0]) - row_lower
    columns = _upper(outer) - column_lower
    stride = rows + 1
    minimum = initial - 1
    maximum = initial - 1 + (columns - 1) * stride + rows - 1
    final = initial + columns * stride
    if minimum < 0 or maximum >= 256 * 256 or final > 2**31 - 1:
        raise base.UnsupportedError(
            "Derived flat indices exceed existing allocation bounds"
        )
    formula = (
        f"({initial - 1} + ({column} - {column_lower}) * {stride} + ({row} - {row_lower}))"
    )
    statement = inner_stages[0]
    start, end = statement.extent.start.offset, statement.extent.end.offset
    text = raw[start:end]
    for lo, hi in sorted(set(accesses), reverse=True):
        text = text[: lo - start] + formula.encode() + text[hi - start :]
    replacement = (
        inner_header
        + "{\n"
        + outer_header
        + "{\n"
        + text.decode()
        + ";\n}\n}\n"
        + counter.spelling
        + f" = {final};"
    )
    fields = {
        "source_sha256": digest(source),
        "start": outer.extent.start.offset,
        "end": outer.extent.end.offset,
        "kind": "FOR_STMT",
    }
    region_id = identity(fields)[:24]
    if not any(
        r.get("region_id") == region_id
        and r.get("start") == fields["start"]
        and r.get("end") == fields["end"]
        and r.get("code") == raw[fields["start"] : fields["end"]].decode()
        for r in description["regions"]
    ):
        raise base.UnsupportedError("Require exact outer source region")
    request = validate_request(
        {
            "claim": "Replace a proven affine flat-buffer counter by its exact index, "
            "restore final local counter, and interchange independent matrix columns. "
            "Keep every floating-point expression and increasing row chain unchanged.",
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
            "family": "affine_flat_counter_elimination",
            "source_sha256": digest(source),
            "index_formula": formula,
            "flat_index_min": minimum,
            "flat_index_max": maximum,
            "final_counter": final,
            "row_lower": row_lower,
            "column_lower": column_lower,
            "row_count": rows,
            "column_count": columns,
            "column_stride": stride,
            "native_verification_required": True,
        },
    }


def propose(source: str, description: dict) -> dict:
    try:
        item = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [item], "unsupported_reason": None}
