"""Bounded independent matrix-to-flat stores with exact affine index derivation.

The existing immutable TSVC allocation contract is required. Proposals preserve
FP expression bytes and never treat pointer aliases or flat-output recurrences as
independent. Native correctness, emitted SIMD and speed remain separate checks.
"""

from __future__ import annotations

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.matrix_schedule_induction import _increment
from eval.tsvc151.source_patch_tools import identity, validate_request


def _upper(loop):
    _, _, node = base._operator(base._children(loop)[1])
    tokens = base._tokens(node)
    return 256 if tokens == ["LEN_2D"] else int(tokens[0])


def _integer(node):
    node = base._unwrap(node)
    tokens = base._tokens(node)
    text = "".join(tokens)
    if text.lstrip("-").isdigit() and len(tokens) in {1, 2}:
        value = int(text)
        if -(2**31) <= value <= 2**31 - 1:
            return value
    raise base.UnsupportedError("Require a signed int literal counter initializer")


def _range(affine, bounds):
    outer, inner, constant = affine
    return (
        (
            constant + outer * bounds[0][0] + inner * bounds[1][0],
            constant + outer * bounds[0][1] + inner * bounds[1][1],
        )
        if outer >= 0 and inner >= 0
        else (
            constant
            + sum(
                c * (lo if c >= 0 else hi)
                for c, (lo, hi) in zip((outer, inner), bounds, strict=True)
            ),
            constant
            + sum(
                c * (hi if c >= 0 else lo)
                for c, (lo, hi) in zip((outer, inner), bounds, strict=True)
            ),
        )
    )


def _affine(node, axes, bounds):
    node = base._unwrap(node)
    kind = node.kind.name
    if kind == "INTEGER_LITERAL":
        result = (0, 0, _integer(node))
    elif kind == "DECL_REF_EXPR":
        if node.spelling in axes and node.referenced == axes[node.spelling][1]:
            result = (1, 0, 0) if axes[node.spelling][0] == 0 else (0, 1, 0)
        elif (
            node.spelling == "LEN_2D"
            and node.referenced is not None
            and node.referenced.semantic_parent.kind.name == "TRANSLATION_UNIT"
        ):
            result = (0, 0, 256)
        else:
            raise base.UnsupportedError("Flat indices may use only the scoped loop axes")
    elif kind == "UNARY_OPERATOR" and base._tokens(node)[0] in {"+", "-"}:
        child = base._children(node)
        if len(child) != 1:
            raise base.UnsupportedError("Ambiguous affine unary expression")
        sign = -1 if base._tokens(node)[0] == "-" else 1
        result = tuple(sign * c for c in _affine(child[0], axes, bounds))
    elif kind == "BINARY_OPERATOR":
        operator, left, right = base._operator(node)
        a, b = _affine(left, axes, bounds), _affine(right, axes, bounds)
        if operator in {"+", "-"}:
            result = tuple(
                x + (y if operator == "+" else -y) for x, y in zip(a, b, strict=True)
            )
        elif operator == "*" and a[:2] == (0, 0):
            result = tuple(a[2] * y for y in b)
        elif operator == "*" and b[:2] == (0, 0):
            result = tuple(b[2] * x for x in a)
        else:
            raise base.UnsupportedError(
                "Flat indices must be affine, without division or effects"
            )
    else:
        raise base.UnsupportedError("Unsupported affine index node")
    lo, hi = _range(result, bounds)
    if lo < -(2**31) or hi > 2**31 - 1:
        raise base.UnsupportedError("Affine index arithmetic may overflow int")
    return result


def _counter(statements, outer, increment):
    counter = _increment(increment)
    if counter.type.spelling != "int" or counter.storage_class.name != "NONE":
        raise base.UnsupportedError("Require a local int flat-store counter")
    declarations = [
        s
        for s in statements
        if s.kind.name == "DECL_STMT" and base._children(s) == [counter]
    ]
    if (
        len(declarations) != 1
        or declarations[0].extent.start.offset >= outer.extent.start.offset
    ):
        raise base.UnsupportedError("Counter declaration must precede the nest")
    initializers = []
    children = base._children(counter)
    if children:
        if len(children) != 1:
            raise base.UnsupportedError("Ambiguous counter initializer")
        initializers.append((declarations[0], _integer(children[0])))
    for statement in statements:
        if statement.kind.name != "BINARY_OPERATOR":
            continue
        op, left, value = base._operator(statement)
        left = base._unwrap(left)
        if left.kind.name == "DECL_REF_EXPR" and left.referenced == counter:
            if op != "=" or statement.extent.start.offset >= outer.extent.start.offset:
                raise base.UnsupportedError(
                    "Require a single preceding counter initializer"
                )
            initializers.append((statement, _integer(value)))
    if len(initializers) != 1:
        raise base.UnsupportedError("Require exactly one counter initializer")
    removed = [declarations[0], initializers[0][0]]
    base._environment([s for s in statements if s not in removed], outer)
    return counter, initializers[0][1]


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise base.UnsupportedError("Description is not bound to this exact source")
    context = split_context(source)
    if not context or any(t in context[1] for t in ("#", "%:", "\\")):
        raise base.UnsupportedError("Require immutable TSVC context without directives")
    tu, fn, _ = function_contract(source)
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == fn.location.file.name
        and d.location.offset >= fn.extent.start.offset
        for d in tu.diagnostics
    ):
        raise base.UnsupportedError("Kernel has compiler diagnostics")
    raw = source.encode()
    body = next(n for n in fn.get_children() if n.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    loops = [s for s in statements if s.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise base.UnsupportedError("Require one rectangular matrix-to-flat nest")
    outer = loops[0]
    out, out_lo, outer_body, outer_header = base._loop(outer, raw)
    nested = base._children(outer_body)
    if len(nested) != 1 or nested[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Require exactly one inner loop")
    inner = nested[0]
    inn, in_lo, inner_body, inner_header = base._loop(inner, raw)
    if out == inn:
        raise base.UnsupportedError("Require distinct scoped axes")
    out_count, in_count = _upper(outer) - out_lo, _upper(inner) - in_lo
    stages = base._children(inner_body)
    increments = [s for s in stages if s.kind.name == "UNARY_OPERATOR"]
    stores = [s for s in stages if s.kind.name == "BINARY_OPERATOR"]
    if len(stores) != 1 or len(stages) != 1 + len(increments) or len(increments) > 1:
        raise base.UnsupportedError(
            "Require one flat store and optional unconditional counter increment"
        )
    store = stores[0]
    op, left, right = base._operator(store)
    left = base._unwrap(left)
    if op != "=" or left.kind.name != "ARRAY_SUBSCRIPT_EXPR":
        raise base.UnsupportedError("Require a simple flat-buffer assignment")
    flat, index = base._children(left)
    flat, index = base._unwrap(flat), base._unwrap(index)
    if (
        flat.kind.name != "DECL_REF_EXPR"
        or flat.spelling != "flat_2d_array"
        or flat.referenced is None
        or flat.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
    ):
        raise base.UnsupportedError(
            "Require the existing named disjoint flat matrix buffer"
        )
    # This accepts only unchanged pure matrix arithmetic; notably, no flat-buffer
    # reads, pointers, scalar refs, calls or reductions can hide a dependence.
    base._expression(right, out, inn, "flat_2d_array")
    counter = None
    final_counter = None
    if increments:
        counter, initial = _counter(statements, outer, increments[0])
        if index.kind.name != "DECL_REF_EXPR" or index.referenced != counter:
            raise base.UnsupportedError(
                "Counter flat store must index that exact local counter"
            )
        first = initial + int(stages[0] == increments[0])
        final_counter = initial + out_count * in_count
        affine = (in_count, 1, first - out_lo * in_count - in_lo)
        if not -(2**31) <= final_counter <= 2**31 - 1:
            raise base.UnsupportedError("Final counter value overflows int")
        index_text = f"({first} + ({out} - {out_lo}) * {in_count} + ({inn} - {in_lo}))"
    else:
        base._environment(statements, outer)
        axes = {
            out: (0, base._children(base._children(outer)[0])[0]),
            inn: (1, base._children(base._children(inner)[0])[0]),
        }
        affine = _affine(
            index, axes, ((out_lo, _upper(outer) - 1), (in_lo, _upper(inner) - 1))
        )
        index_text = raw[index.extent.start.offset : index.extent.end.offset].decode()
    a, b, _ = affine
    if a <= 0 or b <= 0 or not (a >= in_count * b or b >= out_count * a):
        raise base.UnsupportedError(
            "Flat output indices are not a proven injective rectangle"
        )
    minimum, maximum = _range(
        affine, ((out_lo, _upper(outer) - 1), (in_lo, _upper(inner) - 1))
    )
    if minimum < 0 or maximum >= 256 * 256:
        raise base.UnsupportedError(
            "Derived flat indices exceed existing allocation bounds"
        )
    start, end = outer.extent.start.offset, outer.extent.end.offset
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
            if r.get("region_id") == identity(fields)[:24]
            and r.get("start") == start
            and r.get("end") == end
            and r.get("kind") == "FOR_STMT"
            and r.get("code") == raw[start:end].decode()
        ),
        None,
    )
    if region is None:
        raise base.UnsupportedError("Require an exact source-bound replacement region")
    text = raw[store.extent.start.offset : store.extent.end.offset]
    if counter is not None:
        lo, hi = (
            index.extent.start.offset - store.extent.start.offset,
            index.extent.end.offset - store.extent.start.offset,
        )
        text = text[:lo] + index_text.encode() + text[hi:]
    statement = text.decode() + ";\n"
    # Orient the output contiguously if its affine axes are column-major. For a
    # counter output retain original contiguous store order and remove its chain.
    interchange = counter is None and b >= out_count * a
    if counter is None and not interchange:
        raise base.UnsupportedError(
            "Affine output is already row-major; no proposed acceleration"
        )
    replacement = (
        (
            (inner_header + "{\n" + outer_header)
            if interchange
            else (outer_header + "{\n" + inner_header)
        )
        + "{\n"
        + statement
        + "}\n}\n"
    )
    if counter is not None:
        replacement += counter.spelling + f" = {final_counter};"
    request = validate_request(
        {
            "region_id": region["region_id"],
            "replacement": replacement,
            "claim": (
                "Derive a bounded injective matrix-to-flat index under the existing "
                "disjoint allocation contract. Preserve every floating-point expression, "
                "observations and final local counter. Remove its induction chain or "
                "orient independent flat stores contiguously; native verification "
                "remains required."
            ),
            "headers": [],
            "inputs": [],
        },
        40,
    )
    return {
        "request": request,
        "metadata": {
            "family": "rectangular_matrix_to_flat",
            "source_sha256": digest(source),
            "flat_index_min": minimum,
            "flat_index_max": maximum,
            "flat_affine_coefficients": list(affine),
            "final_counter": final_counter,
            "counter_eliminated": counter is not None,
            "interchanged": interchange,
            "outer_lower": out_lo,
            "inner_lower": in_lo,
            "outer_count": out_count,
            "inner_count": in_count,
            "fp_expression_bytes_unchanged": True,
            "native_verification_required": True,
            "scope": "Bounded structural family; native correctness/SIMD/speed unverified",
        },
    }


def propose(source: str, description: dict) -> dict:
    try:
        proposal = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
