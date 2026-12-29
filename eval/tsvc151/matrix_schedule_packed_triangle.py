"""Replace a proved packed-triangle address recurrence with a row-major traversal."""

import operator
import re

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.matrix_schedule_domains import _finish
from eval.tsvc151.matrix_schedule_expanded import _statement_bytes


def _int_values(expr, index, domain, state=None):
    """Evaluate pure signed int expressions over the entire bounded index domain."""
    expr = base._unwrap(expr)
    if expr.type.spelling != "int":
        raise ValueError("Index expression must use plain signed int arithmetic")
    if expr.kind.name == "DECL_REF_EXPR" and expr.referenced == index:
        return domain
    if state and expr.kind.name == "DECL_REF_EXPR" and expr.referenced == state[0]:
        return state[1]
    tokens = base._tokens(expr)
    if expr.kind.name == "INTEGER_LITERAL" and re.fullmatch(r"0|[1-9]\d*", tokens[0]):
        return [int(tokens[0])] * len(domain)
    if expr.kind.name != "BINARY_OPERATOR":
        raise ValueError("Unknown input to index recurrence")
    op, lhs, rhs = base._operator(expr)
    operations = {
        "+": operator.add,
        "-": operator.sub,
        "*": operator.mul,
        "/": operator.floordiv,
    }
    if op not in operations:
        raise ValueError("Unsupported integer operation")
    left, right = (
        _int_values(lhs, index, domain, state),
        _int_values(rhs, index, domain, state),
    )
    if op == "/" and (min(left) < 0 or min(right) <= 0):
        raise ValueError("Require nonnegative numerator and positive denominator")
    result = [operations[op](a, b) for a, b in zip(left, right, strict=True)]
    if min(result) < -(2**31) or max(result) >= 2**31:
        raise ValueError("Overflow in original index computation")
    return result


def _extent(node):
    node = base._unwrap(node)
    (token,) = base._tokens(node)
    if (
        token == "LEN_2D"
        and node.referenced
        and node.referenced.semantic_parent.kind.name == "TRANSLATION_UNIT"
    ):
        return token, 256
    if (
        node.kind.name == "INTEGER_LITERAL"
        and re.fullmatch(r"[1-9]\d*", token)
        and int(token) <= 256
    ):
        return token, int(token)
    raise ValueError("Extent must be a bounded decimal literal or the global extent")


def _pure_rhs(node, row, col, constants):
    node = base._unwrap(node)
    if node.kind.name in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        tokens = [t for t in node.get_tokens() if t.kind.name != "COMMENT"]
        if len(tokens) == 1 and tokens[0].kind.name == "LITERAL":
            return
        raise ValueError("Source-position-dependent constants cannot be relocated")
    if (
        node.kind.name == "DECL_REF_EXPR"
        and node.referenced
        and node.referenced in constants
    ):
        return
    if node.kind.name == "ARRAY_SUBSCRIPT_EXPR":
        _, first, second = base._matrix(node)
        if (first, second) == ([row], [col]):
            return
    if node.kind.name == "BINARY_OPERATOR":
        op, lhs, rhs = base._operator(node)
        if op in {"+", "-", "*", "/"} and node.type.get_canonical().spelling in {
            "float",
            "double",
        }:
            _pure_rhs(lhs, row, col, constants)
            _pure_rhs(rhs, row, col, constants)
            return
    raise ValueError("Require pure cell arithmetic over readonly matrices and constants")


def _check_packed_rows(low, high, shift, row_high):
    row_low = low + shift
    if not 0 <= row_low < row_high:
        raise ValueError("Empty or out-of-bounds triangular row domain")
    end = -1
    for row in range(row_low, row_high):
        offset = row * (row + 1) // 2
        first = offset + low
        last = offset + min(high - 1, row - shift)
        if first <= end or last >= 256 * 256:
            raise ValueError("Overlapping or out-of-bounds packed row addresses")
        end = last


def _assigned_value(statement, variable, expected):
    op, lhs, rhs = base._operator(statement)
    lhs = base._unwrap(lhs)
    if (
        op != expected
        or lhs.kind.name != "DECL_REF_EXPR"
        or lhs.referenced is None
        or lhs.referenced != variable
    ):
        raise ValueError("Unexpected write to loop state")
    return rhs


def _address_seed(pre, stages, column, columns):
    """Prove each column seed, including optional state carried between columns."""
    seed, inner, *post = stages
    constants, variables = [], []
    for declaration in pre:
        if declaration.kind.name != "DECL_STMT":
            raise ValueError("Require declarations before the nest")
        (var,) = base._children(declaration)
        children = base._children(var)
        if (
            var.type.get_canonical().spelling
            in {"const float", "const double", "const int"}
            and children
            and base._constant(children[-1])
        ):
            constants.append(var)
        elif base._tokens(var)[:2] == ["int", var.spelling]:
            variables.append(var)
        else:
            raise ValueError("Unknown pre-loop state")
    if seed.kind.name == "DECL_STMT":
        (counter,) = base._children(seed)
        if base._tokens(counter)[:3] != ["int", counter.spelling, "="]:
            raise ValueError("Require plain locally initialized int counter")
        (seed_expr,) = base._children(counter)
        declare = "int "
    else:
        (counter,) = [v for v in variables if base._tokens(v) == ["int", v.spelling]]
        variables.remove(counter)
        seed_expr = _assigned_value(seed, counter, "=")
        declare = ""
    state = None
    if post or variables:
        (carried,) = variables
        (step,) = post
        if base._tokens(carried)[:3] != ["int", carried.spelling, "="]:
            raise ValueError("Require one initialized int for the carried seed")
        (initial,) = base._children(carried)
        (value,) = _int_values(initial, column, [columns[0]])
        values = []
        for increment in _int_values(_assigned_value(step, carried, "+="), column, columns):
            values.append(value)
            value += increment
            if not -(2**31) <= value < 2**31:
                raise ValueError("Overflow in carried seed")
        state = (carried, values)
    seeds = _int_values(seed_expr, column, columns, state)
    return inner, counter, declare, constants, seeds


def _proposal(source, description):
    context = split_context(source)
    if (
        description.get("source_sha256") != digest(source)
        or not context
        or any(
            token in context[1] for token in ("#", "%:", "\\", "__LINE__", "__COUNTER__")
        )
    ):
        raise ValueError("Require pinned context and exact source region")
    tu, function, _ = function_contract(source)
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == function.location.file.name
        and d.location.offset >= function.extent.start.offset
        for d in tu.diagnostics
    ):
        raise ValueError("Kernel-local compiler error")
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    (outer,) = [s for s in statements if s.kind.name == "FOR_STMT"]
    pre = statements[: statements.index(outer)]
    base._environment(statements[statements.index(outer) + 1 :], outer)
    raw = source.encode()
    col, low, outer_body, _ = base._loop(outer, raw)
    (col_decl,) = base._children(base._children(outer)[0])
    _, _, limit = base._operator(base._children(outer)[1])
    upper, high = _extent(limit)
    if base._tokens(col_decl) != ["int", col, "=", str(low)]:
        raise ValueError("Require a canonical decimal lower bound")
    domain = list(range(low, high))
    inner, counter, declare, constants, seeds = _address_seed(
        pre, base._children(outer_body), col_decl, domain
    )
    if inner.kind.name != "FOR_STMT":
        raise ValueError("Expected triangular inner loop")
    init, comparison, step, inner_body = base._children(inner)
    (row_decl,) = base._children(init)
    row = row_decl.spelling
    op, left, right = base._operator(comparison)
    row_upper, row_high = _extent(right)
    if (
        init.kind.name != "DECL_STMT"
        or base._tokens(row_decl)[:3] != ["int", row, "="]
        or len({row, col, counter.spelling}) != 3
        or row in {upper, row_upper}
        or col == row_upper
        or op != "<"
        or base._tokens(left) != [row]
        or base._tokens(step) not in ([row, "++"], ["++", row])
        or inner_body.kind.name != "COMPOUND_STMT"
    ):
        raise ValueError("Require distinct local axes, fixed bounds and unit increments")
    update, advance = base._children(inner_body)
    (row_init,) = base._children(row_decl)
    starts = _int_values(row_init, col_decl, domain)
    shift = starts[0] - low
    if any(start != col + shift for col, start in zip(domain, starts, strict=True)):
        raise ValueError("Row lower bound must equal the column plus a fixed shift")
    _check_packed_rows(low, high, shift, row_high)
    rows = list(range(low + shift, row_high))
    expected = [j * (j + 1) // 2 + i for i, j in zip(domain, starts, strict=True)]
    steps = _int_values(_assigned_value(advance, counter, "+="), row_decl, rows)
    if seeds != expected or steps != [j + 1 for j in rows]:
        raise ValueError("Index initialization or step does not match packed layout")
    op, lhs, rhs = base._operator(update)
    if (
        op not in {"=", "+=", "-=", "*="}
        or base._unwrap(lhs).kind.name != "ARRAY_SUBSCRIPT_EXPR"
    ):
        raise ValueError("Require one cellwise flat update")
    flat, addr = map(base._unwrap, base._children(base._unwrap(lhs)))
    if (
        flat.spelling != "flat_2d_array"
        or not flat.referenced
        or flat.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
        or addr.kind.name != "DECL_REF_EXPR"
        or addr.referenced is None
        or addr.referenced != counter
    ):
        raise ValueError("Require pinned flat allocation indexed by the local counter")
    _pure_rhs(rhs, row, col, constants)
    col_last = row if shift == 0 else f"{row} {'-' if shift > 0 else '+'} {abs(shift)}"
    condition = f"{col} <= {col_last}"
    if row_high - shift > high:
        condition += f" && {col} < {upper}"
    replacement = (
        f"for (int {row} = {rows[0]}; {row} < {row_upper}; ++{row}) {{\n"
        f"    for (int {col} = {low}; {condition}; ++{col}) {{\n"
        f"        {declare}{counter.spelling} = {row} * ({row} + 1) / 2 + {col};\n"
        f"        {_statement_bytes(update, raw)}\n    }}\n}}"
    )
    proposal = _finish(
        source,
        description,
        outer,
        replacement,
        "packed_triangular_induction",
        "Original seed and step coincide throughout the bounded domain "
        "with T(start_row)+column and row+1. T(row)=row*(row+1)/2 gives "
        "disjoint packed rows; the local counter is unobserved on exit.",
    )
    proposal["metadata"].update(
        body_bytes_unchanged=False, cell_update_bytes_unchanged=True
    )
    return proposal


def propose(source, description):
    try:
        proposal = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
