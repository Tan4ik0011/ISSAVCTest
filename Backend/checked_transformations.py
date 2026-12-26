"""Fail-closed source transformation plans for a deliberately small C++ subset.

The model may select a discovered plan, but it cannot supply replacement C++.
Every application reparses the original source and repeats the precondition
checks.  This module is separate from the older, permissive transformer API.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Mapping

import clang.cindex as clang

from .analyzer import setup_clang


BRANCH_TO_CONDITIONAL = "branch_to_conditional.v1"
ALIAS_VERSIONING = "alias_versioning.v1"
INVARIANT_HOIST = "invariant_hoist.v1"
SPLIT_FIXED_ELEMENT = "split_fixed_element.v1"


@dataclass(frozen=True, slots=True)
class TransformationPlan:
    template_id: str
    source_sha256: str
    loop_offset: int
    node_offset: int
    guarded_sources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TemplateSpec:
    template_id: str
    plan_fields: tuple[str, ...]
    description: str


@dataclass(frozen=True, slots=True)
class AppliedTransformation:
    code: str
    start_byte: int
    end_byte: int
    original_fragment: str
    replacement_fragment: str


class PlanRejected(ValueError):
    def __init__(self, code: str, detail: str):
        self.code = code
        super().__init__(detail)


_VALUE_KINDS = {
    clang.TypeKind.BOOL, clang.TypeKind.CHAR_S, clang.TypeKind.UCHAR,
    clang.TypeKind.SHORT, clang.TypeKind.USHORT, clang.TypeKind.INT,
    clang.TypeKind.UINT, clang.TypeKind.LONG, clang.TypeKind.ULONG,
    clang.TypeKind.LONGLONG, clang.TypeKind.ULONGLONG,
    clang.TypeKind.FLOAT, clang.TypeKind.DOUBLE,
}
_COMPARISONS = {"<", "<=", ">", ">=", "==", "!="}
_PLAN_FIELDS = {"template_id", "source_sha256", "loop_offset", "node_offset"}
REGISTERED_TEMPLATES = (
    TemplateSpec(
        BRANCH_TO_CONDITIONAL,
        ("template_id", "source_sha256", "loop_offset", "node_offset"),
        "One pure if/else assigning the same array element from two array reads",
    ),
    TemplateSpec(
        ALIAS_VERSIONING,
        ("template_id", "source_sha256", "loop_offset", "node_offset", "guarded_sources"),
        "Guard all written-versus-read byte ranges and retain the original loop",
    ),
    TemplateSpec(
        INVARIANT_HOIST,
        ("template_id", "source_sha256", "loop_offset", "node_offset"),
        "Hoist a pure integer parameter expression only when the loop executes",
    ),
    TemplateSpec(
        SPLIT_FIXED_ELEMENT,
        ("template_id", "source_sha256", "loop_offset", "node_offset"),
        "Split a loop at the iteration that changes its fixed-element read",
    ),
)


def parse_transformation_plan(payload: Mapping[str, object]) -> TransformationPlan:
    """Decode an untrusted model response with no extra fields or raw C++."""
    if not isinstance(payload, Mapping):
        raise PlanRejected("plan_structure", "plan fields must match the registered schema exactly")
    template_id = payload.get("template_id")
    expected = _PLAN_FIELDS | ({"guarded_sources"} if template_id == ALIAS_VERSIONING else set())
    if set(payload) != expected:
        raise PlanRejected("plan_structure", "plan fields must match the registered schema exactly")
    digest = payload["source_sha256"]
    loop_offset = payload["loop_offset"]
    node_offset = payload["node_offset"]
    if template_id not in {BRANCH_TO_CONDITIONAL, ALIAS_VERSIONING, INVARIANT_HOIST, SPLIT_FIXED_ELEMENT}:
        raise PlanRejected("unknown_template", f"unsupported template: {template_id}")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise PlanRejected("plan_structure", "invalid source digest")
    if any(type(value) is not int or value < 0 for value in (loop_offset, node_offset)):
        raise PlanRejected("plan_structure", "node offsets must be non-negative integers")
    sources: tuple[str, ...] = ()
    if template_id == ALIAS_VERSIONING:
        raw_sources = payload["guarded_sources"]
        if (
            not isinstance(raw_sources, (tuple, list))
            or not raw_sources
            or any(not isinstance(item, str) or re.fullmatch(r"[A-Za-z_]\w*", item) is None
                   for item in raw_sources)
            or len(set(raw_sources)) != len(raw_sources)
        ):
            raise PlanRejected("plan_structure", "guarded_sources must be unique identifiers")
        sources = tuple(raw_sources)
    return TransformationPlan(template_id, digest, loop_offset, node_offset, sources)


def discover_branch_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    """Expose only branches that the current trusted template can apply."""
    tu = _parse(source, filename)
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    found: list[TransformationPlan] = []
    for loop in _walk(tu.cursor):
        if loop.kind != clang.CursorKind.FOR_STMT or not _same_file(loop, filename):
            continue
        for branch in _direct_branches(loop):
            try:
                _replacement(source.encode("utf-8"), loop, branch, filename)
            except PlanRejected:
                continue
            found.append(TransformationPlan(
                BRANCH_TO_CONDITIONAL, digest,
                loop.extent.start.offset, branch.extent.start.offset,
            ))
    return tuple(found)


def discover_alias_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    """Discover guarded fast loops with a proven elementwise memory footprint."""
    from .checked_alias_versioning import discover_alias_plans as discover
    return discover(source, filename=filename)


def discover_hoist_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    """Find pure integer expressions invariant under one complete loop body."""
    from .checked_invariant_hoist import discover_hoist_plans as discover
    return discover(source, filename=filename)


def discover_checked_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    """Expose the currently implemented catalog without inferring a blocker."""
    plans = (
        *discover_branch_plans(source, filename=filename),
        *discover_alias_plans(source, filename=filename),
        *discover_hoist_plans(source, filename=filename),
        *discover_fixed_element_plans(source, filename=filename),
    )
    return tuple(sorted(plans, key=lambda item: (
        item.loop_offset, item.template_id, item.node_offset, item.guarded_sources,
    )))


def discover_fixed_element_plans(source: str, *, filename: str = "input.cpp") -> tuple[TransformationPlan, ...]:
    from .checked_fixed_element import discover_fixed_element_plans as discover
    return discover(source, filename=filename)


def apply_checked_plan(
    source: str, plan: TransformationPlan, *, filename: str = "input.cpp",
) -> AppliedTransformation:
    """Revalidate and apply one exact AST node; no edits occur on rejection."""
    if plan.template_id != ALIAS_VERSIONING and plan.guarded_sources:
        raise PlanRejected("plan_structure", "guarded_sources is only valid for alias versioning")
    fields = {
        "template_id": plan.template_id,
        "source_sha256": plan.source_sha256,
        "loop_offset": plan.loop_offset,
        "node_offset": plan.node_offset,
    }
    if plan.template_id == ALIAS_VERSIONING:
        fields["guarded_sources"] = plan.guarded_sources
    plan = parse_transformation_plan(fields)
    original = source.encode("utf-8")
    if hashlib.sha256(original).hexdigest() != plan.source_sha256:
        raise PlanRejected("stale_source", "source changed since the plan was made")
    tu = _parse(source, filename)
    matches = [
        loop for loop in _walk(tu.cursor)
        if loop.kind == clang.CursorKind.FOR_STMT
        and _same_file(loop, filename)
        and loop.extent.start.offset == plan.loop_offset
    ]
    if len(matches) != 1:
        raise PlanRejected("ambiguous_loop", "target loop is missing or ambiguous")
    if plan.template_id == BRANCH_TO_CONDITIONAL:
        branches = [
            branch for branch in _direct_branches(matches[0])
            if branch.extent.start.offset == plan.node_offset
        ]
        if len(branches) != 1:
            raise PlanRejected("ambiguous_node", "target branch is missing or ambiguous")
        start, end, replacement = _replacement(original, matches[0], branches[0], filename)
    elif plan.template_id == ALIAS_VERSIONING:
        from .checked_alias_versioning import alias_replacement
        start, end, replacement = alias_replacement(
            original, tu.cursor, matches[0], plan.node_offset, plan.guarded_sources, filename,
        )
    elif plan.template_id == INVARIANT_HOIST:
        from .checked_invariant_hoist import hoist_replacement
        start, end, replacement = hoist_replacement(
            original, tu.cursor, matches[0], plan.node_offset, filename,
        )
    else:
        from .checked_fixed_element import fixed_element_replacement
        start, end, replacement = fixed_element_replacement(
            original, tu.cursor, matches[0], plan.node_offset, filename,
        )
    candidate = original[:start] + replacement + original[end:]
    decoded = candidate.decode("utf-8")
    _parse(decoded, filename, trusted_generated=plan.template_id == ALIAS_VERSIONING)
    return AppliedTransformation(
        code=decoded, start_byte=start, end_byte=end,
        original_fragment=original[start:end].decode("utf-8"),
        replacement_fragment=replacement.decode("utf-8"),
    )


def _parse(source: str, filename: str, *, trusted_generated: bool = False):
    if not filename.endswith((".cpp", ".cc", ".cxx")):
        raise PlanRejected("unsupported_language", "the checked template requires C++17")
    if not trusted_generated and (re.search(r"(?m)^\s*#", source) or "\\\n" in source):
        raise PlanRejected("preprocessor", "preprocessor directives and continuations are unsupported")
    setup_clang()
    try:
        tu = clang.Index.create().parse(
            filename, args=["-x", "c++", "-std=c++17"],
            unsaved_files=[(filename, source)],
        )
    except (clang.LibclangError, OSError) as exc:
        raise PlanRejected("parse_failed", str(exc)) from exc
    errors = [d for d in tu.diagnostics if d.severity >= clang.Diagnostic.Error]
    if errors:
        raise PlanRejected("parse_failed", str(errors[0]))
    return tu


def _walk(cursor):
    yield cursor
    for child in cursor.get_children():
        yield from _walk(child)


def _same_file(cursor, filename: str) -> bool:
    file = cursor.extent.start.file
    return file is not None and file.name.replace("\\", "/") == filename.replace("\\", "/")


def _direct_branches(loop):
    children = list(loop.get_children())
    if len(children) != 4 or children[-1].kind != clang.CursorKind.COMPOUND_STMT:
        return ()
    body = list(children[-1].get_children())
    if len(body) != 1 or body[0].kind != clang.CursorKind.IF_STMT:
        return ()
    return (body[0],)


def _unwrap(node):
    while node.kind == clang.CursorKind.UNEXPOSED_EXPR:
        children = list(node.get_children())
        if len(children) != 1:
            break
        node = children[0]
    return node


def _text(source: bytes, node) -> str:
    return source[node.extent.start.offset:node.extent.end.offset].decode("utf-8")


def _operator_between(source: bytes, node, left, right) -> str:
    return source[left.extent.end.offset:right.extent.start.offset].decode("utf-8").strip()


def _array_read(node, induction_usr: str) -> bool:
    node = _unwrap(node)
    if node.kind != clang.CursorKind.ARRAY_SUBSCRIPT_EXPR:
        return False
    children = list(node.get_children())
    if len(children) != 2:
        return False
    base, index = map(_unwrap, children)
    if base.kind != clang.CursorKind.DECL_REF_EXPR or base.referenced is None:
        return False
    if base.referenced.kind != clang.CursorKind.PARM_DECL:
        return False
    pointer = base.referenced.type.get_canonical()
    if pointer.kind != clang.TypeKind.POINTER or pointer.is_volatile_qualified():
        return False
    pointee = pointer.get_pointee().get_canonical()
    if pointee.kind not in _VALUE_KINDS or pointee.is_volatile_qualified():
        return False
    return (
        index.kind == clang.CursorKind.DECL_REF_EXPR
        and index.referenced is not None
        and index.referenced.get_usr() == induction_usr
        and not node.type.is_volatile_qualified()
    )


def _simple_loop(source: bytes, loop) -> str:
    init, condition, increment, _body = list(loop.get_children())
    declarations = list(init.get_children())
    if init.kind != clang.CursorKind.DECL_STMT or len(declarations) != 1:
        raise PlanRejected("loop_shape", "loop requires one declared induction variable")
    induction = declarations[0]
    if (
        induction.kind != clang.CursorKind.VAR_DECL
        or induction.type.kind not in _VALUE_KINDS
        or induction.type.is_volatile_qualified()
    ):
        raise PlanRejected("loop_shape", "unsupported induction variable")
    if induction.type.kind in {clang.TypeKind.FLOAT, clang.TypeKind.DOUBLE}:
        raise PlanRejected("loop_shape", "floating induction is unsupported")
    init_children = list(induction.get_children())
    if len(init_children) != 1 or init_children[0].kind != clang.CursorKind.INTEGER_LITERAL:
        raise PlanRejected("loop_shape", "loop start must be an integer literal")
    cond_children = list(condition.get_children())
    if condition.kind != clang.CursorKind.BINARY_OPERATOR or len(cond_children) != 2:
        raise PlanRejected("loop_shape", "loop bound must be a simple comparison")
    left, right = map(_unwrap, cond_children)
    if (
        left.kind != clang.CursorKind.DECL_REF_EXPR
        or left.referenced is None
        or left.referenced.get_usr() != induction.get_usr()
        or _operator_between(source, condition, cond_children[0], cond_children[1]) not in {"<", "<="}
    ):
        raise PlanRejected("loop_shape", "loop must advance toward a fixed upper bound")
    if right.kind == clang.CursorKind.DECL_REF_EXPR:
        if right.referenced is None or right.referenced.kind != clang.CursorKind.PARM_DECL:
            raise PlanRejected("loop_shape", "upper bound must be a value parameter")
        if right.referenced.type.kind not in _VALUE_KINDS:
            raise PlanRejected("loop_shape", "upper bound has an unsupported type")
    elif right.kind != clang.CursorKind.INTEGER_LITERAL:
        raise PlanRejected("loop_shape", "upper bound must be a parameter or literal")
    inc_children = list(increment.get_children())
    inc_ref = _unwrap(inc_children[0]) if len(inc_children) == 1 else None
    if (
        increment.kind != clang.CursorKind.UNARY_OPERATOR
        or inc_ref is None or inc_ref.kind != clang.CursorKind.DECL_REF_EXPR
        or inc_ref.referenced is None
        or inc_ref.referenced.get_usr() != induction.get_usr()
        or _text(source, increment).replace(" ", "") not in {
            f"++{induction.spelling}", f"{induction.spelling}++",
        }
    ):
        raise PlanRejected("loop_shape", "loop increment must be ++induction")
    return induction.get_usr()


def _replacement(source: bytes, loop, branch, filename: str) -> tuple[int, int, bytes]:
    if not _same_file(branch, filename):
        raise PlanRejected("macro_expansion", "branch is not in the source file")
    induction_usr = _simple_loop(source, loop)
    if_children = list(branch.get_children())
    if len(if_children) != 3:
        raise PlanRejected("branch_shape", "an explicit if/else is required")
    condition, then, otherwise = if_children
    if then.kind != clang.CursorKind.BINARY_OPERATOR or otherwise.kind != clang.CursorKind.BINARY_OPERATOR:
        raise PlanRejected("branch_shape", "both branches must be plain assignments")
    assignments = []
    for statement in (then, otherwise):
        pair = list(statement.get_children())
        if len(pair) != 2 or _operator_between(source, statement, pair[0], pair[1]) != "=":
            raise PlanRejected("branch_shape", "both branches must use plain assignment")
        lhs, rhs = pair
        if not _array_read(lhs, induction_usr) or not _array_read(rhs, induction_usr):
            raise PlanRejected("side_effects", "assignment operands must be simple array accesses")
        if _unwrap(lhs).type.kind != _unwrap(rhs).type.kind:
            raise PlanRejected("type_mismatch", "assignment operand types must match")
        assignments.append((lhs, rhs))
    (left_a, right_a), (left_b, right_b) = assignments
    if _text(source, left_a) != _text(source, left_b):
        raise PlanRejected("different_destinations", "both branches must write the same element")
    if _unwrap(right_a).type.kind != _unwrap(right_b).type.kind:
        raise PlanRejected("type_mismatch", "conditional arms must have identical scalar types")
    if condition.kind != clang.CursorKind.BINARY_OPERATOR:
        raise PlanRejected("condition_shape", "condition must be a simple comparison")
    operands = list(condition.get_children())
    if len(operands) != 2 or _operator_between(source, condition, operands[0], operands[1]) not in _COMPARISONS:
        raise PlanRejected("condition_shape", "unsupported condition operator")
    for operand in operands:
        scalar = _unwrap(operand)
        if scalar.kind not in {clang.CursorKind.INTEGER_LITERAL, clang.CursorKind.FLOATING_LITERAL}:
            if not _array_read(scalar, induction_usr):
                raise PlanRejected("side_effects", "condition must contain only array reads and literals")
    start, end = branch.extent.start.offset, branch.extent.end.offset
    if start < loop.extent.start.offset or end >= loop.extent.end.offset:
        raise PlanRejected("source_range", "branch range is outside the selected loop")
    if source[end:end + 1] != b";" or not source[start:end].lstrip().startswith(b"if"):
        raise PlanRejected("source_range", "branch is not an unbraced if/else statement")
    end += 1
    replacement = (
        f"{_text(source, left_a)} = ({_text(source, condition)} ? "
        f"{_text(source, right_a)} : {_text(source, right_b)});"
    ).encode("utf-8")
    return start, end, replacement
