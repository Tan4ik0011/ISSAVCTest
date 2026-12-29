"""Independent matrix-cell blocking and bounded readonly transpose staging.

Only source-derived independent-cell domains are supported. Every candidate
still needs the original-reference isolated numerical and performance checks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.source_patch_tools import identity, validate_request


@dataclass
class Domain:
    row: str
    column: str
    row_lower: int
    row_upper: int
    column_lower: int
    column_upper: int
    triangular: bool
    strict_lower: bool
    outer: object
    body: object
    right: object
    output: str


def _upper(loop):
    _, _, upper = base._operator(base._children(loop)[1])
    upper = base._unwrap(upper)
    tokens = base._tokens(upper)
    if tokens == ["LEN_2D"]:
        if (
            upper.referenced is None
            or upper.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
        ):
            raise base.UnsupportedError("Extent must resolve to the immutable global")
        return 256
    if len(tokens) == 1 and tokens[0].isdigit() and 0 < int(tokens[0]) <= 256:
        return int(tokens[0])
    raise base.UnsupportedError("Require a fixed matrix extent within 256")


def _reads(node, row, column, output, strict_lower):
    node = base._unwrap(node)
    if node.kind.name in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return []
    if node.kind.name == "ARRAY_SUBSCRIPT_EXPR":
        matrix, first, second = base._matrix(node)
        current = (first, second) == ([row], [column])
        transposed = (first, second) == ([column], [row])
        # For column < row, the transposed cell is outside the write domain.
        if matrix == output and not (current or (strict_lower and transposed)):
            raise base.UnsupportedError("Output read overlaps another written cell")
        if not (current or transposed):
            raise base.UnsupportedError("Only current or transposed readonly cells")
        return [(node, matrix, transposed)]
    if node.kind.name == "BINARY_OPERATOR":
        operator, left, right = base._operator(node)
        if operator in {"+", "-", "*", "/"}:
            return _reads(left, row, column, output, strict_lower) + _reads(
                right, row, column, output, strict_lower
            )
    raise base.UnsupportedError("Require pure unchanged matrix arithmetic")


def _domain(source, description):
    if description.get("source_sha256") != digest(source):
        raise base.UnsupportedError("Description does not match the exact source")
    context = split_context(source)
    if not context or any(token in context[1] for token in ("#", "%:", "\\")):
        raise base.UnsupportedError("Require immutable TSVC context without directives")
    tu, function, _ = function_contract(source)
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == function.location.file.name
        and d.location.offset >= function.extent.start.offset
        for d in tu.diagnostics
    ):
        raise base.UnsupportedError("Kernel-local compiler diagnostics")
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    loops = [s for s in statements if s.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise base.UnsupportedError("Require one independent matrix nest")
    outer = loops[0]
    base._environment(statements, outer)
    raw = source.encode()
    outer_var, outer_lower, outer_body, _ = base._loop(outer, raw)
    outer_upper = _upper(outer)
    children = base._children(outer_body)
    if len(children) != 1 or children[0].kind.name != "FOR_STMT":
        raise base.UnsupportedError("Require exactly one inner matrix loop")
    inner = children[0]
    triangular = strict_lower = False
    try:
        inner_var, inner_lower, inner_body, _ = base._loop(inner, raw)
        inner_upper = _upper(inner)
    except base.UnsupportedError:
        parts = base._children(inner)
        if [n.kind.name for n in parts] != [
            "DECL_STMT",
            "BINARY_OPERATOR",
            "UNARY_OPERATOR",
            "COMPOUND_STMT",
        ]:
            raise base.UnsupportedError("Unsupported inner domain") from None
        declarations = base._children(parts[0])
        if len(declarations) != 1 or declarations[0].type.spelling != "int":
            raise base.UnsupportedError(
                "Require one local integer triangular axis"
            ) from None
        inner_var = declarations[0].spelling
        inner_body = parts[-1]
        header = " ".join(
            t.spelling
            for t in inner.get_tokens()
            if t.extent.start.offset < inner_body.extent.start.offset
            and t.kind.name != "COMMENT"
        )
        pattern = (
            rf"for \( int {re.escape(inner_var)} = {re.escape(outer_var)} ; "
            rf"{re.escape(inner_var)} < (LEN_2D|[0-9]+) ; "
            rf"(?:\+\+ {re.escape(inner_var)}|{re.escape(inner_var)} \+\+) \)"
        )
        name = re.escape(inner_var)
        strict_pattern = (
            rf"for \( int {name} = 0 ; {name} < {re.escape(outer_var)} ; "
            rf"(?:\+\+ {name}|{name} \+\+) \)"
        )
        strict_lower = bool(re.fullmatch(strict_pattern, header))
        if outer_lower != 0 or not (strict_lower or re.fullmatch(pattern, header)):
            raise base.UnsupportedError(
                "Require zero-based lower-triangular domain"
            ) from None
        if strict_lower:
            # The existing bound parser accepts leading zeros as decimal.
            # Restrict the new domain to the global extent or plain decimal bounds.
            _, _, bound = base._operator(base._children(outer)[1])
            if base._tokens(base._unwrap(bound)) not in (["LEN_2D"], [str(outer_upper)]):
                raise base.UnsupportedError(
                    "Require an unambiguous decimal extent"
                ) from None
        inner_upper = outer_upper if strict_lower else _upper(inner)
        if inner_upper != outer_upper:
            raise base.UnsupportedError("Triangular upper bounds must agree") from None
        inner_lower, triangular = 0, True
    if outer_var == inner_var:
        raise base.UnsupportedError("Distinct scoped matrix axes required")
    assignments = base._children(inner_body)
    if len(assignments) != 1 or assignments[0].kind.name != "BINARY_OPERATOR":
        raise base.UnsupportedError("Require one independent-cell assignment")
    operator, left, right = base._operator(assignments[0])
    if operator != "=":
        raise base.UnsupportedError("Require a plain matrix assignment")
    output, first, second = base._matrix(left)
    if sorted([first, second]) != sorted([[outer_var], [inner_var]]):
        raise base.UnsupportedError("Store must be a bijective current matrix cell")
    row, column = first[0], second[0]
    if triangular:
        lower_axes = (outer_var, inner_var) if strict_lower else (inner_var, outer_var)
        if (row, column) != lower_axes:
            raise base.UnsupportedError("Triangular assignment must address [row][column]")
    row_bounds = (
        (outer_lower, outer_upper) if row == outer_var else (inner_lower, inner_upper)
    )
    col_bounds = (
        (outer_lower, outer_upper) if column == outer_var else (inner_lower, inner_upper)
    )
    domain = Domain(
        row,
        column,
        *row_bounds,
        *col_bounds,
        triangular,
        strict_lower,
        outer,
        inner_body,
        right,
        output,
    )
    reads = _reads(right, row, column, output, strict_lower)
    return domain, reads, function


def _staging_operands(domain, reads):
    if domain.triangular and not domain.strict_lower:
        return []
    return sorted(
        {
            matrix
            for _, matrix, transpose in reads
            if transpose and (matrix != domain.output or domain.strict_lower)
        }
    )


def _replacement(source, domain, reads, tile, staging):
    raw = source.encode()
    row, column = domain.row, domain.column
    body_start, body_end = domain.body.extent.start.offset, domain.body.extent.end.offset
    body = raw[body_start:body_end]
    stem = "isac_tile_" + digest(source)[:12]
    tokens = {t.spelling for t in domain.outer.get_tokens()}
    while any(stem + suffix in tokens for suffix in ("_rb", "_cb", "_re", "_ce", "_data")):
        stem += "x"
    rb, cb, re_, ce, data = (
        stem + suffix for suffix in ("_rb", "_cb", "_re", "_ce", "_data")
    )
    staged = None
    if staging:
        choices = _staging_operands(domain, reads)
        if not choices:
            raise base.UnsupportedError("Transpose staging needs a readonly footprint")
        staged = choices[0]
        for node, matrix, transpose in sorted(
            reads, key=lambda item: item[0].extent.start.offset, reverse=True
        ):
            if matrix != staged or not transpose:
                continue
            start, end = (
                node.extent.start.offset - body_start,
                node.extent.end.offset - body_start,
            )
            text = f"{data}[{row} - {rb}][{column} - {cb}]".encode()
            body = body[:start] + text + body[end:]
    row_upper, col_upper = domain.row_upper, domain.column_upper
    column_tile_bound = re_ if domain.triangular else str(col_upper)
    code = (
        "{\n"
        + f"for (int {rb} = {domain.row_lower}; {rb} < {row_upper}; {rb} += {tile}) {{\n"
        + f"const int {re_} = ({rb} + {tile} < {row_upper}) "
        + f"? {rb} + {tile} : {row_upper};\n"
        + f"for (int {cb} = {domain.column_lower}; "
        + f"{cb} < {column_tile_bound}; {cb} += {tile}) {{\n"
        + f"const int {ce} = ({cb} + {tile} < {col_upper}) ? {cb} + {tile} : {col_upper};\n"
    )
    if staging:
        row_start = rb
        if domain.strict_lower:
            row_start = f"({column} + 1 > {rb} ? {column} + 1 : {rb})"
        code += (
            f"float {data}[{tile}][{tile}];\n"
            + f"for (int {column} = {cb}; {column} < {ce}; ++{column}) {{\n"
            + f"for (int {row} = {row_start}; {row} < {re_}; ++{row}) {{\n"
            + f"{data}[{row} - {rb}][{column} - {cb}] "
            + f"= {staged}[{column}][{row}];\n}}\n}}\n"
        )
    condition = f"{column} < {ce}" + (f" && {column} <= {row}" if domain.triangular else "")
    if domain.strict_lower:
        condition = f"{column} < ({ce} < {row} ? {ce} : {row})"
    code += (
        f"for (int {row} = {rb}; {row} < {re_}; ++{row}) {{\n"
        + f"for (int {column} = {cb}; {condition}; ++{column}) "
        + body.decode()
        + "\n}\n}\n}\n}"
    )
    return code, staged


def propose(source: str, description: dict) -> dict:
    try:
        domain, reads, _ = _domain(source, description)
        raw = source.encode()
        start, end = domain.outer.extent.start.offset, domain.outer.extent.end.offset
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
            raise base.UnsupportedError("Require the exact original outer-loop region")
        parameters = [(8, False), (16, False), (32, False)]
        if _staging_operands(domain, reads):
            parameters.append((16, True))
        proposals = []
        for tile, staging in parameters:
            replacement, staged = _replacement(source, domain, reads, tile, staging)
            request = validate_request(
                {
                    "region_id": region_id,
                    "replacement": replacement,
                    "headers": [],
                    "inputs": [],
                    "claim": "Block independent cells retaining their exact domain and "
                    "floating-point operation order. Optional readonly transpose staging "
                    "uses a bounded local float tile and no changed global state.",
                },
                40,
            )
            metadata = {
                "family": "independent_cell_tiles",
                "source_sha256": digest(source),
                "tile": tile,
                "transpose_staging": staging,
                "staged_matrix": staged,
                "triangular": domain.triangular,
                "row_bounds": [domain.row_lower, domain.row_upper],
                "column_bounds": [domain.column_lower, domain.column_upper],
                "temporary_bytes": tile * tile * 4 if staging else 0,
                "fp_operation_order_preserved": True,
                "native_verification_required": True,
            }
            if domain.strict_lower:
                metadata["strict_lower_triangle"] = True
            proposals.append({"request": request, "metadata": metadata})
        return {"supported": True, "proposals": proposals, "unsupported_reason": None}
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
