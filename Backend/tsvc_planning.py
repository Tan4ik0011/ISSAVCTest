"""Prioritize source-derived TSVC2 tasks without claiming transformation legality.

This inventory is separate from the frozen production search policies. It accepts
only original pinned codelets and never reads candidate or qualification history.
"""

from __future__ import annotations

from typing import Any

from .candidate_patch import function_contract
from .generation_context import arithmetic_policy
from .transformation_hints import transformation_families
from .tsvc_context import source_case

VERSION = "tsvc2_source_plan_v1"
LOOPS = {"FOR_STMT", "WHILE_STMT", "DO_STMT"}
ASSIGNMENTS = {"=", "+=", "-=", "*=", "/=", "&=", "|=", "^=", "<<=", ">>="}
FP_TYPES = {"float", "double", "long double"}


def _unwrap(node: Any) -> Any:
    while node.kind.name in {"UNEXPOSED_EXPR", "PAREN_EXPR"}:
        children = list(node.get_children())
        if len(children) != 1:
            break
        node = children[0]
    return node


def _identity(node: Any) -> str:
    return node.referenced.get_usr() if node.referenced else ""


def _references(node: Any) -> set[str]:
    return {_identity(child) for child in node.walk_preorder()
            if child.kind.name == "DECL_REF_EXPR" and child.referenced}


def _operator(node: Any, children: list[Any]) -> str:
    if len(children) != 2:
        return ""
    return "".join(token.spelling for token in node.get_tokens()
                   if children[0].extent.end.offset <= token.extent.start.offset
                   < children[1].extent.start.offset)


def _tokens(node: Any) -> str:
    return " ".join(token.spelling for token in node.get_tokens())


def _array(node: Any) -> tuple[str, list[Any]]:
    """Unwrap the base and dimensions without treating index loads as the base."""
    indices = []
    current = _unwrap(node)
    while current.kind.name == "ARRAY_SUBSCRIPT_EXPR":
        children = list(current.get_children())
        if len(children) != 2:
            return "", []
        indices.append(children[1])
        current = _unwrap(children[0])
    return _identity(current), indices


def _syntax_features(function: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Conservative syntactic flags; names and comments do not select a recipe."""
    features: dict[str, Any] = {
        "loop_count": 0, "nested_loops": False, "control_flow": False,
        "scalar_fp_recurrence": False, "indirect_access": False,
        "indirect_write": False, "fixed_element_hazard": False,
        "helper_calls": False, "pointer_alias": False, "shifted_self_access": False,
    }
    evidence: list[dict[str, Any]] = []
    seen = set()

    def record(kind: str, node: Any) -> None:
        key = (kind, node.extent.start.offset, node.extent.end.offset)
        if key not in seen:
            seen.add(key)
            evidence.append({"kind": kind, "line": node.location.line,
                             "expression": _tokens(node)[:400]})

    def visit(node: Any, depth: int = 0) -> None:
        kind = node.kind.name
        children = list(node.get_children())
        if kind in LOOPS:
            features["loop_count"] += 1
            features["nested_loops"] |= depth > 0
            inspect_loop(node)
            depth += 1
        if depth and kind in {
            "IF_STMT", "SWITCH_STMT", "CONDITIONAL_OPERATOR", "GOTO_STMT",
            "BREAK_STMT", "CONTINUE_STMT",
        }:
            features["control_flow"] = True
            record("control_flow", node)
        if kind == "CALL_EXPR":
            features["helper_calls"] = True
            record("helper_call", node)
        if (kind in {"BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR"}
                and _operator(node, children) in ASSIGNMENTS and children):
            lhs = _unwrap(children[0])
            if lhs.kind.name == "DECL_REF_EXPR" and lhs.type.kind.name == "POINTER":
                features["pointer_alias"] = True
                record("pointer_alias", node)
        if kind == "VAR_DECL" and node.type.kind.name == "POINTER" and children:
            features["pointer_alias"] = True
            record("pointer_alias", node)
        for child in children:
            visit(child, depth)

    def inspect_loop(loop: Any) -> None:
        children = list(loop.get_children())
        if not children:
            return
        body = children[-1]
        body_nodes = list(body.walk_preorder())
        induction = {_identity(child) or child.get_usr()
                     for child in children[0].walk_preorder()
                     if child.kind.name == "VAR_DECL"}
        for header in children[:-1]:
            for child in header.walk_preorder():
                if (child.kind.name == "UNARY_OPERATOR"
                        and any(token.spelling in {"++", "--"}
                                for token in child.get_tokens())):
                    induction.update(_references(child))
        modified = set(induction)
        writes = []
        write_offsets = set()
        for node in body_nodes:
            parts = list(node.get_children())
            if (node.kind.name == "UNARY_OPERATOR" and parts
                    and any(token.spelling in {"++", "--"} for token in node.get_tokens())):
                modified.update(_references(parts[0]))
            if node.kind.name not in {
                "BINARY_OPERATOR", "COMPOUND_ASSIGNMENT_OPERATOR",
            } or len(parts) != 2:
                continue
            operator = _operator(node, parts)
            if operator not in ASSIGNMENTS:
                continue
            lhs = _unwrap(parts[0])
            if lhs.kind.name == "DECL_REF_EXPR":
                modified.add(_identity(lhs))
                if lhs.type.get_canonical().spelling in FP_TYPES:
                    self_update = operator != "=" or _identity(lhs) in _references(parts[1])
                    condition_use = any(
                        other.kind.name in {"IF_STMT", "CONDITIONAL_OPERATOR"}
                        and list(other.get_children())
                        and _identity(lhs) in _references(list(other.get_children())[0])
                        for other in body_nodes
                    )
                    if self_update or condition_use:
                        features["scalar_fp_recurrence"] = True
                        record("scalar_fp_recurrence", node)
            if lhs.kind.name == "ARRAY_SUBSCRIPT_EXPR":
                base, indices = _array(lhs)
                writes.append((base, indices, lhs))
                current = lhs
                while current.kind.name == "ARRAY_SUBSCRIPT_EXPR":
                    write_offsets.add(current.extent.start.offset)
                    current = _unwrap(list(current.get_children())[0])
                if any(any(n.kind.name == "ARRAY_SUBSCRIPT_EXPR"
                           for n in index.walk_preorder()) for index in indices):
                    features["indirect_write"] = True
                    record("indirect_write", lhs)
        reads = []
        # A multidimensional access contains nested subscript cursors for its
        # row object. Those cursors are address construction, not separate loads.
        access_ends: dict[int, int] = {}
        for node in body_nodes:
            if node.kind.name == "ARRAY_SUBSCRIPT_EXPR":
                start = node.extent.start.offset
                access_ends[start] = max(access_ends.get(start, 0), node.extent.end.offset)
        for node in body_nodes:
            if node.kind.name != "ARRAY_SUBSCRIPT_EXPR":
                continue
            if node.extent.end.offset < access_ends[node.extent.start.offset]:
                continue
            base, indices = _array(node)
            if any(any(n.kind.name == "ARRAY_SUBSCRIPT_EXPR"
                       for n in index.walk_preorder()) for index in indices):
                features["indirect_access"] = True
                record("indirect_access", node)
            if node.extent.start.offset not in write_offsets:
                reads.append((base, indices, node))
        for write_base, write_indices, write in writes:
            for read_base, read_indices, read in reads:
                if not write_base or write_base != read_base:
                    continue
                write_tokens = [_tokens(index) for index in write_indices]
                if write_tokens == [_tokens(index) for index in read_indices]:
                    continue
                features["shifted_self_access"] = True
                record("shifted_self_access", write)
                write_refs = set().union(*(_references(i) for i in write_indices))
                read_refs = set().union(*(_references(i) for i in read_indices))
                # A scalar changed by the loop cannot define an invariant slot.
                fixed_read = not read_refs.intersection(modified)
                fixed_write = not write_refs.intersection(modified)
                if (fixed_read and write_refs.intersection(induction)) or (
                    fixed_write and read_refs.intersection(induction)
                ):
                    features["fixed_element_hazard"] = True
                    record("fixed_element_hazard", read if fixed_read else write)

    visit(function)
    return features, evidence


def _goal(identity: str, instruction: str, *proofs: str) -> dict[str, Any]:
    return {"id": identity, "instruction": instruction,
            "requires_proof": list(proofs), "arithmetic_mode": "strict"}


def plan_source(source: str) -> dict[str, Any]:
    """Build one ordered, strict task list from a pinned original TSVC2 codelet."""
    case = source_case(source)
    if case is None:
        raise ValueError("TSVC2 planning requires a pinned original catalog source.")
    _, function, _ = function_contract(source)
    features, evidence = _syntax_features(function)
    families = {family["id"]: family for family in transformation_families(source)}
    goals = []
    blockers = ["dependence_legality_unknown"]
    tier = "direct"

    def add_family(identity: str) -> None:
        if identity in families:
            keys = ("id", "instruction", "requires_proof", "arithmetic_mode")
            goals.append({key: families[identity][key] for key in keys})

    if features["helper_calls"] and not features["loop_count"]:
        tier = "review"
        blockers.append("helper_body_outside_replaceable_function")
        goals.append(_goal(
            "helper_review", "Review useful work inside the immutable helper before "
            "attempting a replacement. Helpers must remain unchanged; returning the "
            "same call is not a new SIMD transformation.",
            "helper effects, aliases, termination and observation remain identical",
            "useful work in the replaceable function must be demonstrated",
        ))
    elif features["fixed_element_hazard"]:
        tier = "boundary"
        blockers.append("fixed_element_read_write_hazard")
        goals.append(_goal(
            "boundary_split", "Derive an ordered boundary region where a write may "
            "change a loop-invariant element read by the same loop. Consider separate "
            "regions only after proving the actual write/read crossing; do not hoist "
            "the old element across its update. Pack only independently legal work.",
            "every read observes the same value in source order, including the crossing",
            "exact loop coverage, bounds, aliases and typed FP operations",
        ))
    if features["scalar_fp_recurrence"]:
        if tier == "direct":
            tier = "ordered"
        blockers.append("ordered_fp_state")
        goals.append(_goal(
            "ordered_term_pack", "Keep scalar FP state updates and comparisons in "
            "SOURCE order. Pack only independent useful term computations; a "
            "horizontal reduction or replicated recurrence lanes are insufficient.",
            "exact typed FP operation tree, scalar order and special values",
            "terms are independent and used by the original state update",
        ))
    if features["indirect_access"]:
        if tier == "direct":
            tier = "indexed"
        blockers.append("indirect_indices_and_conflicts_unknown")
        add_family("indexed_lanes")
    if features["shifted_self_access"] and not features["fixed_element_hazard"]:
        if tier == "direct":
            tier = "ordered"
        blockers.append("same_buffer_cross_iteration_dependence_unknown")
        goals.append(_goal(
            "dependency_preserving_schedule", "Analyze same-buffer accesses with "
            "different indices before choosing a packed schedule. Preserve every "
            "true dependence; use only proven independent regions or source-order work.",
            "complete cross-iteration read/write ordering and original addresses",
            "no recurrence closed form, reassociation or stronger alias assumption",
        ))
    if features["control_flow"]:
        if tier == "direct":
            tier = "control"
        blockers.append("predicates_inactive_writes_and_exit_order")
        add_family("control_regions")
    if features["nested_loops"]:
        if tier == "direct":
            tier = "layout"
        blockers.append("layout_and_loop_schedule_require_proof")
        add_family("layout_schedule")
    if features["pointer_alias"]:
        blockers.append("pointer_alias_state_must_be_preserved")
    if not goals:
        add_family("independent_pack")
    if not goals:
        tier = "review"
        goals.append(_goal(
            "source_review", "Review the complete SOURCE for a useful independent "
            "region. Unknown syntax remains unsupported for automatic simplification.",
            "a legal useful transformation must be established before execution",
        ))
    return {
        "version": VERSION, "case_id": case["id"],
        "source_sha256": case["source_sha256"], "harness_kind": "tsvc_context",
        "features": features, "evidence": evidence, "blockers": blockers,
        "legality": "unknown; source syntax is not a dependence proof",
        "tier": tier, "goals": goals, "next_goal": goals[0],
        "arithmetic_policy": arithmetic_policy()["instruction"],
        "checks": {"correctness": "not_run", "simd": "not_run", "speedup": "not_measured"},
    }
