"""Separate the final per-column state from independent per-cell updates."""

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.matrix_schedule_domains import _finish
from eval.tsvc151.matrix_schedule_expanded import _statement_bytes
from eval.tsvc151.matrix_schedule_repeated import _assignment, _reads, _vector


def _bounds(loop, raw):
    index, lower, body, header = base._loop(loop, raw)
    init, cond, _, _ = base._children(loop)
    _, _, upper = base._operator(cond)
    (limit,) = base._tokens(upper)
    if base._tokens(init) != ["int", index, "=", str(lower), ";"] or (
        limit != "LEN_2D" and str(int(limit)) != limit
    ):
        raise ValueError("Require canonical bounded integer literals")
    return index, lower, body, header, limit


def _check_reads(expr, row, col, state, output, expected_state_index):
    state_reads = 0
    for kind, name, first, second in _reads(expr):
        if kind == "matrix":
            if (first, second) == ([row], [col]):
                continue
            if name != output and (first, second) == ([col], [row]):
                continue
        elif name == state and first == expected_state_index:
            state_reads += 1
            continue
        elif name != state and first in ([col], [row]):
            continue
        raise ValueError("Cross-cell read or hidden state dependence")
    if not state_reads:
        raise ValueError("Require explicit state flow in both stages")


def _proposal(source, description):
    context = split_context(source)
    if not context or description.get("source_sha256") != digest(source):
        raise ValueError("Require an exact source-bound TSVC allocation contract")
    if any(text in context[1] for text in ("#", "%:", "\\", "__LINE__", "__COUNTER__")):
        raise ValueError("Preprocessor edits are unsupported")
    tu, fn, _ = function_contract(source)
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == fn.location.file.name
        and d.location.offset >= fn.extent.start.offset
        for d in tu.diagnostics
    ):
        raise ValueError("Kernel-local compiler diagnostics")
    raw = source.encode()
    body = next(k for k in fn.get_children() if k.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    (outer,) = [s for s in statements if s.kind.name == "FOR_STMT"]
    base._environment(statements, outer)
    col, low, outer_body, col_header, _ = _bounds(outer, raw)
    (inner,) = base._children(outer_body)
    if inner.kind.name != "FOR_STMT":
        raise ValueError("Require two nested loops")
    row, _, inner_body, row_header, row_end = _bounds(inner, raw)
    if low < 1 or row == col or "LEN_2D" in {row, col}:
        raise ValueError("Require an untouched predecessor and distinct indices")
    producer, consumer = base._children(inner_body)
    state_lhs, value = _assignment(producer)
    matrix_lhs, result = _assignment(consumer)
    state, index = _vector(state_lhs)
    output, row_index, col_index = base._matrix(matrix_lhs)
    if index != [col] or (row_index, col_index) != ([row], [col]):
        raise ValueError("Require one vector overwrite and one distinct matrix cell")
    _check_reads(value, row, col, state, output, [col, "-", "1"])
    _check_reads(result, row, col, state, output, [col])

    # Every row sees the same final predecessor. Only the last row affects the
    # next column. Its own matrix inputs in this column are still untouched.
    final_update = _statement_bytes(producer, raw)
    local = "isac_cell_value"
    while local in source:
        local += "_"
    value_text = raw[value.extent.start.offset : value.extent.end.offset].decode()
    matrix_update = _statement_bytes(consumer, raw).encode()
    start = consumer.extent.start.offset
    # Replace each validated current-state read, preserving parentheses and
    # conversion to the stored float before use by the consumer.
    uses = []
    for node in result.walk_preorder():
        if node.kind.name == "ARRAY_SUBSCRIPT_EXPR":
            target, _ = base._children(node)
            if base._unwrap(target).spelling == state:
                uses.append(
                    (node.extent.start.offset - start, node.extent.end.offset - start)
                )
    if not uses:
        raise ValueError("Could not bind the current-state expression")
    for begin, end in sorted(uses, reverse=True):
        matrix_update = matrix_update[:begin] + local.encode() + matrix_update[end:]
    replacement = (
        f"{col_header}{{\nconst int {row} = {row_end} - 1;\n{final_update}\n}}\n"
        f"{row_header}{{\n{col_header}{{\nconst float {local} = {value_text};\n"
        f"{matrix_update.decode()}\n}}\n}}"
    )
    proposal = _finish(
        source,
        description,
        outer,
        replacement,
        "last_row_state_chain",
        "Each column inherits the preceding column's last row state. Preserve the ordered "
        "last-row chain, then independently compute each row's rounded cell value.",
    )
    proposal["metadata"].update(
        body_bytes_unchanged=False, state_base=state, matrix_base=output
    )
    return proposal


def propose(source, description):
    try:
        proposal = _proposal(source, description)
    except (KeyError, ValueError, StopIteration) as error:
        return {"supported": False, "proposals": [], "unsupported_reason": str(error)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
