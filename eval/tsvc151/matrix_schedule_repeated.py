"""Hoist a repeated deterministic vector chain before independent matrix cells.

The proposal needs the existing strict isolated native checks. Removing repeated
evaluation relies on the existing contract excluding observable FP environment
and NaN payloads; expressions and each retained chain's ordering are unchanged.
"""

from __future__ import annotations

from Backend.candidate_patch import digest, function_contract
from Backend.tsvc_context import split_context
from eval.tsvc151 import matrix_schedule_control as old
from eval.tsvc151.matrix_schedule_expanded import _statement_bytes
from eval.tsvc151.source_patch_tools import identity, validate_request

VECTORS = frozenset({"a", "b", "c", "d", "e", "x"})


def _vector(node):
    node = old._unwrap(node)
    if node.kind.name != "ARRAY_SUBSCRIPT_EXPR":
        raise old.UnsupportedError("Require a vector access")
    base, index = old._children(node)
    base = old._unwrap(base)
    if (
        base.kind.name != "DECL_REF_EXPR"
        or base.spelling not in VECTORS
        or base.referenced is None
        or base.referenced.semantic_parent.kind.name != "TRANSLATION_UNIT"
    ):
        raise old.UnsupportedError("Require an immutable named vector base")
    return base.spelling, old._tokens(index)


def _reads(node):
    node = old._unwrap(node)
    kind = node.kind.name
    if kind == "ARRAY_SUBSCRIPT_EXPR":
        first = old._unwrap(old._children(node)[0])
        if first.kind.name == "ARRAY_SUBSCRIPT_EXPR":
            name, row, column = old._matrix(node)
            return [("matrix", name, row, column)]
        name, index = _vector(node)
        return [("vector", name, index, [])]
    if kind in {"INTEGER_LITERAL", "FLOATING_LITERAL"}:
        return []
    if kind == "CSTYLE_CAST_EXPR" and node.type.get_canonical().spelling == "float":
        children = [c for c in old._children(node) if c.kind.name != "TYPE_REF"]
        if len(children) == 1 and old._unwrap(children[0]).kind.name in {
            "INTEGER_LITERAL",
            "FLOATING_LITERAL",
        }:
            return []
    if kind == "BINARY_OPERATOR":
        operator, left, right = old._operator(node)
        if operator in {"+", "-", "*", "/"}:
            return _reads(left) + _reads(right)
    raise old.UnsupportedError("Only unchanged pure array arithmetic and float literals")


def _assignment(node):
    if node.kind.name != "BINARY_OPERATOR":
        raise old.UnsupportedError("Producer and consumer require simple assignments")
    operator, left, right = old._operator(node)
    if operator != "=":
        raise old.UnsupportedError("Assignment must overwrite, not accumulate")
    return left, right


def _proposal(source, description):
    if description.get("source_sha256") != digest(source):
        raise old.UnsupportedError("Description is not bound to this exact source")
    context = split_context(source)
    if not context or any(t in context[1] for t in ("#", "%:", "\\")):
        raise old.UnsupportedError("Require immutable TSVC context without directives")
    tu, function, _ = function_contract(source)
    if any(
        d.severity >= 3
        and d.location.file
        and d.location.file.name == function.location.file.name
        and d.location.offset >= function.extent.start.offset
        for d in tu.diagnostics
    ):
        raise old.UnsupportedError("Kernel-local compiler diagnostics")
    raw = source.encode()
    body = next(c for c in function.get_children() if c.kind.name == "COMPOUND_STMT")
    statements = old._children(body)
    loops = [c for c in statements if c.kind.name == "FOR_STMT"]
    if len(loops) != 1:
        raise old.UnsupportedError("Require one top-level perfect nest")
    outer_node = loops[0]
    old._environment(statements, outer_node)
    outer, _, outer_body, outer_header = old._loop(outer_node, raw)
    children = old._children(outer_body)
    if len(children) != 1 or children[0].kind.name != "FOR_STMT":
        raise old.UnsupportedError("Require exactly one inner loop")
    inner_node = children[0]
    inner, lower, inner_body, inner_header = old._loop(inner_node, raw)
    if inner == outer or lower < 1:
        raise old.UnsupportedError(
            "Require distinct indices and untouched predecessor seed"
        )
    stages = old._children(inner_body)
    if len(stages) != 2:
        raise old.UnsupportedError("Require exactly vector producer then matrix consumer")
    producer_left, producer_right = _assignment(stages[0])
    producer, index = _vector(producer_left)
    if index != [inner]:
        raise old.UnsupportedError("Producer must overwrite current inner-index cell")
    producer_reads = _reads(producer_right)
    recurrence_reads = 0
    for kind, name, first, _ in producer_reads:
        if kind != "vector":
            raise old.UnsupportedError("Producer must not read matrix state")
        if name == producer:
            if first != [inner, "-", "1"]:
                raise old.UnsupportedError("Producer may only read its preceding cell")
            recurrence_reads += 1
        elif first not in ([inner], [inner, "-", "1"]):
            raise old.UnsupportedError("Producer inputs must be invariant per inner index")
    if not recurrence_reads:
        raise old.UnsupportedError("Require an explicit deterministic predecessor chain")
    matrix_left, matrix_right = _assignment(stages[1])
    output, row, column = old._matrix(matrix_left)
    if row != [inner] or column != [outer]:
        raise old.UnsupportedError("Consumer store must be bijective [inner][outer]")
    for kind, name, first, second in _reads(matrix_right):
        if kind == "vector":
            if first != [inner]:
                raise old.UnsupportedError("Consumer vectors require the same inner index")
        elif name == output:
            if (first, second) != ([inner], [outer]):
                raise old.UnsupportedError("Consumer output reads must be current-cell")
        elif (first, second) not in (([inner], [outer]), ([outer], [inner])):
            raise old.UnsupportedError("Readonly matrices require current/transposed cells")
    # Producer alone writes a vector; consumer alone writes a disjoint matrix.
    # Every outer pass would re-create the same vector from the untouched seed
    # and unchanged readonly inputs. Keep one chain and its exact statement bytes.
    producer_text = _statement_bytes(stages[0], raw)
    consumer_text = _statement_bytes(stages[1], raw)
    replacement = inner_header + "{\n" + producer_text + "\n}\n"
    replacement += inner_header + "{\n" + outer_header + "{\n" + consumer_text + "\n}\n}"
    start, end = outer_node.extent.start.offset, outer_node.extent.end.offset
    fields = {
        "source_sha256": digest(source),
        "start": start,
        "end": end,
        "kind": "FOR_STMT",
    }
    region_id = identity(fields)[:24]
    if not any(
        r.get("kind") == "FOR_STMT"
        and r.get("region_id") == region_id
        and r.get("start") == start
        and r.get("end") == end
        and r.get("code") == raw[start:end].decode()
        for r in description["regions"]
    ):
        raise old.UnsupportedError("No exact source-bound replacement region")
    request = validate_request(
        {
            "claim": "Hoist repeated deterministic inner vector chain, seeded outside its "
            "write range and independent of outer index, to one identical ordered pass. "
            "Then enumerate independent matrix cells row-major with unchanged expressions "
            "and final vector state under the existing strict TSVC allocation contract.",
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
            "family": "repeated_invariant_vector_chain",
            "source_sha256": digest(source),
            "producer_base": producer,
            "consumer_base": output,
            "unchanged_seed_index": lower - 1,
            "producer_recurrence_reads": recurrence_reads,
            "expression_bytes_unchanged": True,
            "retained_chain_order_unchanged": True,
            "removed_repeated_identical_evaluations": True,
            "outer_domain_nonempty": True,
            "native_verification_required": True,
            "numerical_basis": "Existing contract excludes FP environment and NaN payloads",
            "alias_basis": "Existing immutable TSVC named-allocation contract",
            "scope": "Structural proposal only; no correctness/SIMD/speed certification",
        },
    }


def propose(source: str, description: dict) -> dict:
    """Return one source-derived repeated-chain proposal or explicit rejection."""
    try:
        proposal = _proposal(source, description)
    except (ValueError, KeyError, StopIteration) as exc:
        return {"supported": False, "proposals": [], "unsupported_reason": str(exc)}
    return {"supported": True, "proposals": [proposal], "unsupported_reason": None}
