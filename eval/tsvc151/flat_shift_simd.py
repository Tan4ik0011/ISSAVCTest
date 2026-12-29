"""Dependence-bounded AVX2 proposals for aliased unit-stride flat-buffer updates.

The original pointer assignments remain intact. This is a source-only recognizer,
not an equivalence proof: all proposals need the existing strict native checks.
"""

from __future__ import annotations

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as base
from eval.tsvc151.source_patch_tools import identity, validate_request

FLAT = "flat_2d_array"
VECTORS = frozenset({"a", "b", "c", "d", "e", "x"})
ALIASES = frozenset({"xx", "yy"})
WIDTH = 8
EMITTED_SYMBOLS = frozenset(
    {"__m256", "_mm256_loadu_ps", "_mm256_storeu_ps", "_mm256_add_ps"}
)


def _global(node, names):
    node = base._unwrap(node)
    if (
        node.kind.name != "DECL_REF_EXPR"
        or node.spelling not in names
        or node.referenced is None
        or node.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
    ):
        raise base.UnsupportedError("Require an immutable named global allocation/alias")
    return node.spelling


def _integer(node, constants):
    node = base._unwrap(node)
    tokens = base._tokens(node)
    if node.kind.name == "INTEGER_LITERAL" and len(tokens) == 1 and tokens[0].isdigit():
        value = int(tokens[0])
    elif (
        node.kind.name == "DECL_REF_EXPR"
        and node.referenced is not None
        and node.referenced.hash in constants
    ):
        value = constants[node.referenced.hash]
    elif node.kind.name == "UNARY_OPERATOR" and tokens[0] in {"+", "-"}:
        children = base._children(node)
        if len(children) != 1:
            raise base.UnsupportedError("Ambiguous integer offset")
        value = _integer(children[0], constants) * (-1 if tokens[0] == "-" else 1)
    elif node.kind.name == "BINARY_OPERATOR":
        op, left, right = base._operator(node)
        if op not in {"+", "-"}:
            raise base.UnsupportedError(
                "Offsets require fixed integer addition/subtraction"
            )
        a, b = _integer(left, constants), _integer(right, constants)
        value = a + b if op == "+" else a - b
    else:
        raise base.UnsupportedError("Offsets must be source-fixed local integer values")
    if not -(2**31) <= value < 2**31:
        raise base.UnsupportedError("Integer offset overflows int")
    return value


def _pointer(node, aliases, constants):
    node = base._unwrap(node)
    if node.kind.name == "DECL_REF_EXPR":
        name = _global(node, {FLAT, *ALIASES})
        if name == FLAT:
            return 0
        if name not in aliases:
            raise base.UnsupportedError(
                "Incoming pointer alias is not established by source"
            )
        return aliases[name]
    if node.kind.name == "BINARY_OPERATOR":
        op, left, right = base._operator(node)
        if op in {"+", "-"}:
            offset = _integer(right, constants)
            result = _pointer(left, aliases, constants) + (offset if op == "+" else -offset)
            if not 0 <= result <= 65536:
                raise base.UnsupportedError(
                    "Intermediate pointer arithmetic exceeds allocation"
                )
            return result
    raise base.UnsupportedError("Pointer binding must be flat base plus a fixed offset")


def _prefix(statements):
    constants, aliases = {}, {}
    reserved = {FLAT, *VECTORS, *ALIASES, "n", "arg_info", "tsvc_observed_scalar"}
    for statement in statements:
        if statement.kind.name == "DECL_STMT":
            declarations = base._children(statement)
            if len(declarations) != 1:
                raise base.UnsupportedError(
                    "Require one fixed local integer per declaration"
                )
            declaration = declarations[0]
            if (
                declaration.kind.name != "VAR_DECL"
                or declaration.type.get_canonical().spelling not in {"int", "const int"}
                or declaration.spelling in reserved
                or len(base._children(declaration)) != 1
            ):
                raise base.UnsupportedError("Only nonshadowing initialized integer locals")
            constants[declaration.hash] = _integer(
                base._children(declaration)[0], constants
            )
        elif statement.kind.name == "BINARY_OPERATOR":
            op, left, right = base._operator(statement)
            if op != "=":
                raise base.UnsupportedError("Prefix contains an unsupported state update")
            name = _global(left, ALIASES)
            # Resolve now: yy=xx retains this value if xx is rebound afterwards.
            aliases[name] = _pointer(right, aliases, constants)
            if not 0 <= aliases[name] <= 65536:
                raise base.UnsupportedError("Alias formation exceeds the flat allocation")
        else:
            raise base.UnsupportedError("Unsupported prefix effect")
    return constants, aliases


def _index(node, index, constants):
    node = base._unwrap(node)
    if node.kind.name == "DECL_REF_EXPR" and node.referenced == index:
        return 0
    if node.kind.name == "BINARY_OPERATOR":
        op, left, right = base._operator(node)
        left = base._unwrap(left)
        if (
            left.kind.name == "DECL_REF_EXPR"
            and left.referenced == index
            and op in {"+", "-"}
        ):
            value = _integer(right, constants)
            return value if op == "+" else -value
    raise base.UnsupportedError("Subscripts must use this loop index plus a fixed offset")


def _access(node, index, constants, aliases):
    node = base._unwrap(node)
    if (
        node.kind.name != "ARRAY_SUBSCRIPT_EXPR"
        or node.type.get_canonical().spelling != "float"
    ):
        raise base.UnsupportedError("Require a scalar float array element")
    pointer, subscript = base._children(node)
    pointer = base._unwrap(pointer)
    offset = _index(subscript, index, constants)
    if pointer.kind.name == "DECL_REF_EXPR" and pointer.spelling in VECTORS:
        return _global(pointer, VECTORS), offset
    return FLAT, _pointer(pointer, aliases, constants) + offset


def _loop(loop, size):
    children = base._children(loop)
    if len(children) != 4 or [c.kind.name for c in children] != [
        "DECL_STMT",
        "BINARY_OPERATOR",
        "UNARY_OPERATOR",
        "COMPOUND_STMT",
    ]:
        raise base.UnsupportedError("Require one braced counted loop")
    declarations = base._children(children[0])
    if len(declarations) != 1 or declarations[0].type.spelling != "int":
        raise base.UnsupportedError("Require a scoped int loop index")
    index = declarations[0]
    if len(base._children(index)) != 1 or base._tokens(base._children(index)[0]) != ["0"]:
        raise base.UnsupportedError("Loop lower bound must be zero")
    increment = base._tokens(children[2])
    if increment not in ([index.spelling, "++"], ["++", index.spelling]):
        raise base.UnsupportedError("Loop step must be exactly +1")
    if base._unwrap(base._children(children[2])[0]).referenced != index:
        raise base.UnsupportedError("Increment must refer to the scoped loop index")
    op, left, upper = base._operator(children[1])
    left = base._unwrap(left)
    if op != "<" or left.kind.name != "DECL_REF_EXPR" or left.referenced != index:
        raise base.UnsupportedError("Require increasing index below the size bound")
    upper = base._unwrap(upper)
    subtract = 0
    if upper.kind.name == "BINARY_OPERATOR":
        op, upper, one = base._operator(upper)
        if op != "-" or base._tokens(one) != ["1"]:
            raise base.UnsupportedError("Upper bound must be n or n-1")
        upper = base._unwrap(upper)
        subtract = 1
    if upper.kind.name != "DECL_REF_EXPR" or upper.referenced != size:
        raise base.UnsupportedError(
            "Upper bound must resolve to the original size parameter"
        )
    return index, children[-1], subtract


def _statement(node, raw):
    start, end = node.extent.start.offset, node.extent.end.offset
    while raw[end : end + 1] in (b" ", b"\t", b"\r", b"\n"):
        end += 1
    if raw[end : end + 1] != b";":
        raise base.UnsupportedError("Assignment has no exact semicolon boundary")
    return raw[start : end + 1].decode()


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise base.UnsupportedError("Description is not bound to this exact source")
    context = split_context(source)
    if not context or any(t in context[1] for t in ("#", "%:", "\\")):
        raise base.UnsupportedError("Require immutable TSVC context without directives")
    tu, function, signature = function_contract(source)
    if signature[1:] != ("float", (("n", "int"), ("arg_info", "void *"))):
        raise base.UnsupportedError("Require the existing TSVC size/signature contract")
    if function.spelling in EMITTED_SYMBOLS or any(
        node.kind.name == "VAR_DECL" and node.spelling in EMITTED_SYMBOLS
        for node in function.walk_preorder()
    ):
        raise base.UnsupportedError("Source declaration shadows an emitted SIMD symbol")
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == function.location.file.name
        and d.location.offset >= function.extent.start.offset
        for d in tu.diagnostics
    ):
        raise base.UnsupportedError("Kernel-local compiler diagnostics")
    raw = source.encode()
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = base._children(body)
    loops = [s for s in statements if s.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise base.UnsupportedError("Require exactly one top-level flat update loop")
    loop = loops[0]
    position = statements.index(loop)
    constants, aliases = _prefix(statements[:position])
    base._environment(statements[position:], loop)
    size = next(function.get_arguments())
    index, inner, subtract = _loop(loop, size)
    stores = base._children(inner)
    if len(stores) != 1 or stores[0].kind.name != "BINARY_OPERATOR":
        raise base.UnsupportedError("Require one unconditional flat element store")
    assignment = stores[0]
    op, lhs, rhs = base._operator(assignment)
    if op != "=":
        raise base.UnsupportedError("Require simple assignment")
    output_base, write = _access(lhs, index, constants, aliases)
    rhs = base._unwrap(rhs)
    if output_base != FLAT or rhs.kind.name != "BINARY_OPERATOR":
        raise base.UnsupportedError(
            "Require flat output and a single floating-point addition"
        )
    op, left, right = base._operator(rhs)
    if op != "+":
        raise base.UnsupportedError("Only the unchanged float addition is supported")
    operands = [_access(n, index, constants, aliases) for n in (left, right)]
    flat = [offset for name, offset in operands if name == FLAT]
    vectors = [(name, offset) for name, offset in operands if name in VECTORS]
    if len(flat) != 1 or len(vectors) != 1 or vectors[0][1] != 0:
        raise base.UnsupportedError(
            "Require one flat read and one disjoint named vector[i]"
        )
    read = flat[0]
    if min(read, write) < 0 or max(read, write) + 31999 - subtract >= 65536:
        raise base.UnsupportedError(
            "Flat accesses exceed the fixed allocation over the size domain"
        )
    distance = write - read
    if 0 < distance < WIDTH:
        raise base.UnsupportedError(
            "Forward dependence distance is smaller than SIMD width"
        )
    start, end = loop.extent.start.offset, loop.extent.end.offset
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
        raise base.UnsupportedError("No exact source-bound loop region")
    tokens = {token.spelling for token in function.get_tokens()}
    stem = "isac_flat_" + digest(source)[:12]
    while any(stem + suffix in tokens for suffix in ("_left", "_right", "_sum")):
        stem += "x"
    i = index.spelling
    bound = "n" if not subtract else "(n - 1)"
    loads = [f"_mm256_loadu_ps(&{name}[{i} + ({offset})])" for name, offset in operands]
    replacement = (
        "{\n"
        + f"int {i} = 0;\n"
        + f"for (; {i} + {WIDTH} <= {bound}; {i} += {WIDTH}) {{\n"
        + f"const __m256 {stem}_left = {loads[0]};\n"
        + f"const __m256 {stem}_right = {loads[1]};\n"
        + f"const __m256 {stem}_sum = _mm256_add_ps({stem}_left, {stem}_right);\n"
        + f"_mm256_storeu_ps(&{FLAT}[{i} + ({write})], {stem}_sum);\n}}\n"
        + f"for (; {i} < {bound}; ++{i}) {{\n{_statement(assignment, raw)}\n}}\n}}"
    )
    request = validate_request(
        {
            "claim": "Resolve source-established flat aliases and process "
            "eight increasing iterations with all reads before stores. Preserve exact "
            "addition operand order, pointer state and scalar tail. Forward dependence "
            "is allowed only when its source-derived distance is at least SIMD width.",
            "region_id": region_id,
            "replacement": replacement,
            "headers": ["immintrin.h"],
            "inputs": [],
        },
        40,
    )
    return {
        "request": request,
        "metadata": {
            "family": "dependence_bounded_flat_shift_avx2",
            "source_sha256": digest(source),
            "flat_write_offset": write,
            "flat_read_offset": read,
            "forward_dependence_distance": distance,
            "simd_width": WIDTH,
            "flat_allocation_elements": 65536,
            "size_domain_max": 32000,
            "size_bound_subtract": subtract,
            "all_reads_before_chunk_store": True,
            "unaligned_accesses": True,
            "native_verification_required": True,
            "scope": "structural proposal, not a numerical or performance proof",
        },
    }


def propose(source: str, description: dict) -> dict:
    try:
        proposal = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
