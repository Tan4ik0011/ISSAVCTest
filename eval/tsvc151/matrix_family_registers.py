"""Source-derived register stripes for increasing per-column FP recurrences.

Only disjoint named TSVC matrices and a single pure float recurrence are handled.
Every row result is stored; expression association and dependent row order stay
unchanged. An invariant row-zero guard uses all-active SIMD or scalar active
columns, never arithmetic on inactive columns. Proposals need native validation.
"""

from __future__ import annotations

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.source_patch_tools import identity, validate_request

OPERATIONS = {"+": "add", "-": "sub", "*": "mul", "/": "div"}
EMITTED_NAMES = {
    "__m256",
    "_mm256_loadu_ps",
    "_mm256_storeu_ps",
    "_mm256_add_ps",
    "_mm256_sub_ps",
    "_mm256_mul_ps",
    "_mm256_div_ps",
    "_mm256_cmp_ps",
    "_mm256_movemask_ps",
    "_mm256_setzero_ps",
    "_CMP_GT_OQ",
}


def _upper(loop):
    _, _, value = base._operator(base._children(loop)[1])
    tokens = base._tokens(value)
    return 256 if tokens == ["LEN_2D"] else int(tokens[0])


def _zero(node):
    node = base._unwrap(node)
    if node.kind.name == "CSTYLE_CAST_EXPR":
        children = [n for n in base._children(node) if n.kind.name != "TYPE_REF"]
        return (
            node.type.get_canonical().spelling == "float"
            and len(children) == 1
            and _zero(children[0])
        )
    if node.kind.name not in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return False
    tokens = base._tokens(node)
    if len(tokens) != 1:
        return False
    try:
        return float(tokens[0].rstrip("fFlL")) == 0.0
    except ValueError:
        return False


def _expression(node, row, column, output, previous):
    node = base._unwrap(node)
    if node.type.get_canonical().spelling != "float":
        raise base.UnsupportedError("Every recurrence arithmetic node must have float type")
    if node.kind.name == "ARRAY_SUBSCRIPT_EXPR":
        matrix, first, second = base._matrix(node)
        if matrix == output:
            if first != [row, "-", "1"] or second != [column]:
                raise base.UnsupportedError(
                    "Output reads must be the preceding row, same column"
                )
            previous.append(node)
            return ("previous",)
        if first != [row] or second != [column]:
            raise base.UnsupportedError(
                "Readonly matrices must use current row/column cells"
            )
        return ("matrix", matrix)
    if node.kind.name == "BINARY_OPERATOR":
        operator, left, right = base._operator(node)
        if operator not in OPERATIONS:
            raise base.UnsupportedError("Only pure unchanged float arithmetic is supported")
        return (
            operator,
            _expression(left, row, column, output, previous),
            _expression(right, row, column, output, previous),
        )
    raise base.UnsupportedError(
        "Scalar state, calls, casts and other effects are unsupported"
    )


def _parse(source, description):
    if description.get("source_sha256") != digest(source):
        raise base.UnsupportedError("Description is not bound to this exact source")
    context = split_context(source)
    if not context or any(token in context[1] for token in ("#", "%:", "\\")):
        raise base.UnsupportedError(
            "Require immutable TSVC context and no kernel directives"
        )
    tu, fn, _ = function_contract(source)
    if fn.spelling in EMITTED_NAMES:
        raise base.UnsupportedError("Function name shadows an emitted SIMD symbol")
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == fn.location.file.name
        and d.location.offset >= fn.extent.start.offset
        for d in tu.diagnostics
    ):
        raise base.UnsupportedError("Kernel-local compiler diagnostics")
    raw = source.encode()
    body = next(n for n in fn.get_children() if n.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    loops = [n for n in statements if n.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise base.UnsupportedError("Require one top-level recurrence nest")
    outer = loops[0]
    base._environment(statements, outer)
    ov, olo, obody, _ = base._loop(outer, raw)
    inner_statements = base._children(obody)
    guard = None
    if len(inner_statements) == 1 and inner_statements[0].kind.name == "IF_STMT":
        guarded = base._children(inner_statements[0])
        if len(guarded) != 2:
            raise base.UnsupportedError("Guard cannot have else or declarations")
        guard, then = guarded
        if then.kind.name != "COMPOUND_STMT":
            raise base.UnsupportedError("Require braced guarded body")
        inner_statements = base._children(then)
    if len(inner_statements) != 1 or inner_statements[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Require exactly one inner recurrence loop")
    inner = inner_statements[0]
    iv, ilo, ibody, _ = base._loop(inner, raw)
    if ov == iv or {ov, iv} & EMITTED_NAMES:
        raise base.UnsupportedError(
            "Loop indices must be distinct and not shadow SIMD names"
        )
    stores = base._children(ibody)
    if len(stores) != 1 or stores[0].kind.name != "BINARY_OPERATOR":
        raise base.UnsupportedError("Require one simple matrix store")
    op, lhs, rhs = base._operator(stores[0])
    if op != "=":
        raise base.UnsupportedError("Require simple assignment")
    output, first, second = base._matrix(lhs)
    if sorted((first, second)) != sorted(([ov], [iv])):
        raise base.UnsupportedError("Output must cover the two loop axes bijectively")
    row, column = first[0], second[0]
    bounds = {ov: (olo, _upper(outer)), iv: (ilo, _upper(inner))}
    rlo, rhi = bounds[row]
    clo, chi = bounds[column]
    if rlo < 1 or chi - clo < 8:
        raise base.UnsupportedError("Need a valid preceding row and at least eight columns")
    previous = []
    tree = _expression(rhs, row, column, output, previous)
    if len(previous) != 1:
        raise base.UnsupportedError(
            "Require exactly one preceding-row value in the expression"
        )
    if guard is not None:
        operator, left, right = base._operator(guard)
        gbase, grow, gcolumn = base._matrix(left)
        if (
            operator != ">"
            or gbase != output
            or grow != ["0"]
            or gcolumn != [column]
            or column != ov
            or not _zero(right)
        ):
            raise base.UnsupportedError(
                "Guard must be invariant output row-zero cell > float zero"
            )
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
        and r.get("start") == start
        and r.get("end") == end
        and r.get("code") == raw[start:end].decode()
        for r in description["regions"]
    ):
        raise base.UnsupportedError("No exact source-bound outer-loop region")
    stem = "isac_reg_" + digest(source)[:12]
    tokens = {t.spelling for t in fn.get_tokens()}
    while any(name.startswith(stem) for name in tokens):
        stem += "x"
    return {
        "raw": raw,
        "rhs": rhs,
        "previous": previous[0],
        "tree": tree,
        "row": row,
        "column": column,
        "rlo": rlo,
        "rhi": rhi,
        "clo": clo,
        "chi": chi,
        "output": output,
        "guarded": guard is not None,
        "region_id": region_id,
        "stem": stem,
    }


def _vector(tree, spec, column, accumulator):
    if tree[0] == "previous":
        return accumulator
    if tree[0] == "matrix":
        return f"_mm256_loadu_ps(&{tree[1]}[{spec['row']}][{column}])"
    return (
        f"_mm256_{OPERATIONS[tree[0]]}_ps("
        f"{_vector(tree[1], spec, column, accumulator)}, "
        f"{_vector(tree[2], spec, column, accumulator)})"
    )


def _scalar(spec, lower, upper):
    col, row, stem = spec["column"], spec["row"], spec["stem"]
    lhs = f"{spec['output']}[{row}][{col}]"
    scalar = stem + "_scalar"
    rhs, prev, raw = spec["rhs"], spec["previous"], spec["raw"]
    start, end = rhs.extent.start.offset, rhs.extent.end.offset
    value = (
        raw[start : prev.extent.start.offset]
        + scalar.encode()
        + raw[prev.extent.end.offset : end]
    ).decode()
    guarded = (
        f"if ({spec['output']}[0][{col}] > (real_t)0.) {{\n" if spec["guarded"] else ""
    )
    return (
        f"for (int {col} = {lower}; {col} < {upper}; ++{col}) {{\n{guarded}"
        f"float {scalar} = {spec['output']}[{spec['rlo'] - 1}][{col}];\n"
        f"for (int {row} = {spec['rlo']}; {row} < {spec['rhi']}; ++{row}) {{\n"
        f"{scalar} = {value};\n{lhs} = {scalar};\n}}\n"
        + ("}\n" if spec["guarded"] else "")
        + "}\n"
    )


def _chunk(spec, width):
    col, row, stem = spec["column"], spec["row"], spec["stem"]
    declarations, updates, masks = [], [], []
    for offset in range(0, width, 8):
        position = f"{col} + {offset}"
        accumulator = f"{stem}_v{offset // 8}"
        declarations.append(
            f"__m256 {accumulator} = _mm256_loadu_ps(&{spec['output']}"
            f"[{spec['rlo'] - 1}][{position}]);"
        )
        updates.append(
            f"{accumulator} = {_vector(spec['tree'], spec, position, accumulator)};"
        )
        updates.append(
            f"_mm256_storeu_ps(&{spec['output']}[{row}][{position}], {accumulator});"
        )
        masks.append(f"{stem}_mask{offset // 8}")
    dense = (
        "\n".join(declarations)
        + "\n"
        + f"for (int {row} = {spec['rlo']}; {row} < {spec['rhi']}; ++{row}) {{\n"
        + "\n".join(updates)
        + "\n}\n"
    )
    if not spec["guarded"]:
        return dense
    mask_code = "\n".join(
        f"const int {mask} = _mm256_movemask_ps(_mm256_cmp_ps("
        f"_mm256_loadu_ps(&{spec['output']}[0][{col} + {offset}]), "
        "_mm256_setzero_ps(), _CMP_GT_OQ));"
        for mask, offset in zip(masks, range(0, width, 8), strict=True)
    )
    active = " && ".join(f"{mask} == 255" for mask in masks)
    any_active = " || ".join(f"{mask} != 0" for mask in masks)
    # The scalar fallback has its own loop index; capture the outer bound first
    # so a shadowing declaration cannot change its initializer or end condition.
    lower, upper = stem + "_begin", stem + "_end"
    return (
        mask_code
        + "\n"
        + f"if ({active}) {{\n{dense}}} "
        + f"else if ({any_active}) {{\nconst int {lower} = {col};\n"
        + f"const int {upper} = {col} + {width};\n"
        + _scalar(spec, lower, upper)
        + "}\n"
    )


def propose(source: str, description: dict) -> dict:
    try:
        spec = _parse(source, description)
        proposals = []
        for width in (8, 16, 32):
            if width > spec["chi"] - spec["clo"]:
                continue
            col = spec["column"]
            replacement = (
                "{\n"
                + f"int {col} = {spec['clo']};\n"
                + f"for (; {col} + {width} <= {spec['chi']}; {col} += {width}) {{\n"
                + _chunk(spec, width)
                + "}\n"
            )
            if width > 8:
                replacement += (
                    f"for (; {col} + 8 <= {spec['chi']}; {col} += 8) {{\n"
                    + _chunk(spec, 8)
                    + "}\n"
                )
            lower = spec["stem"] + "_tail"
            replacement += (
                f"const int {lower} = {col};\n"
                + _scalar(spec, lower, str(spec["chi"]))
                + "}\n"
            )
            request = validate_request(
                {
                    "claim": "Hold each preceding-row float value in a "
                    "register while processing rows in the original order. "
                    "Store every row result. SIMD only independent columns; "
                    "keep the FP expression tree. For invariant guards, "
                    "inactive columns do no arithmetic and mixed blocks use "
                    "the original scalar recurrence.",
                    "region_id": spec["region_id"],
                    "replacement": replacement,
                    "headers": ["immintrin.h"],
                    "inputs": [],
                },
                40,
            )
            proposals.append(
                {
                    "request": request,
                    "metadata": {
                        "family": "guarded_register_column_recurrence"
                        if spec["guarded"]
                        else "register_column_recurrence",
                        "source_sha256": digest(source),
                        "stripe_columns": width,
                        "simd_width": 8,
                        "row_lower": spec["rlo"],
                        "row_upper": spec["rhi"],
                        "column_lower": spec["clo"],
                        "column_upper": spec["chi"],
                        "row_order_preserved": True,
                        "every_row_result_stored": True,
                        "fp_tree_preserved": True,
                        "guarded": spec["guarded"],
                        "inactive_arithmetic": False,
                        "native_verification_required": True,
                    },
                }
            )
        return {
            "supported": bool(proposals),
            "proposals": proposals,
            "unsupported_reason": None,
        }
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
