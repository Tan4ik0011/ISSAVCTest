"""Structured regions containing one or more ordered vectorizable loops.

The region IR is deliberately code-free.  It records loop ownership and order
so a planner never flattens accesses from different loop levels into one fake
loop.  A later lowering stage may handle a single target loop directly or an
ordered sequence as several independent plans.
"""

from __future__ import annotations

from dataclasses import dataclass

from .ast.ir import FunctionIR, LoopInfo


@dataclass(frozen=True, slots=True)
class RegionLoopIR:
    loop_id: str
    parent_id: str | None
    line: int
    induction_variable: str
    depth: int
    leaf: bool
    access_count: int


@dataclass(frozen=True, slots=True)
class TransformationRegionIR:
    region_id: str
    root_loop_id: str
    start_line: int
    end_line: int
    loops: tuple[RegionLoopIR, ...]
    target_loop_ids: tuple[str, ...]
    preserves_source_order: bool
    rejection_reasons: tuple[str, ...] = ()

    @property
    def structurally_valid(self) -> bool:
        return bool(self.target_loop_ids) and not self.rejection_reasons

    @property
    def lowering_mode(self) -> str:
        if len(self.target_loop_ids) == 1:
            return "single_loop"
        return "ordered_loop_sequence"


def _walk(root: LoopInfo) -> list[tuple[LoopInfo, int]]:
    result: list[tuple[LoopInfo, int]] = []

    def visit(loop: LoopInfo, depth: int) -> None:
        result.append((loop, depth))
        for child in sorted(loop.nested, key=lambda item: (item.line, item.col)):
            visit(child, depth + 1)

    visit(root, 0)
    return result


def build_transformation_region(
    function: FunctionIR,
    root_loop_id: str,
) -> TransformationRegionIR:
    """Build a bounded ordered region rooted at an existing LoopInfo."""
    root = function.loop_map.get(root_loop_id)
    if root is None:
        raise ValueError(f"unknown root loop: {root_loop_id}")

    walked = _walk(root)
    target_loops = [
        loop for loop, _depth in walked
        if not loop.nested and bool(loop.memory_accesses)
    ]
    reasons: list[str] = []
    if not target_loops:
        reasons.append("region_has_no_memory_leaf_loop")
    for loop in target_loops:
        if loop.has_early_exit:
            reasons.append(f"early_exit:{loop.id}")
        if loop.has_branching or loop.has_conditional_operator:
            reasons.append(f"branching:{loop.id}")
        if loop.function_calls:
            reasons.append(f"function_call:{loop.id}")

    loops = tuple(
        RegionLoopIR(
            loop_id=loop.id,
            parent_id=loop.parent_id,
            line=loop.line,
            induction_variable=loop.induction_var,
            depth=depth,
            leaf=not loop.nested,
            access_count=len(loop.memory_accesses),
        )
        for loop, depth in walked
    )
    end_line = root.line + root.source_text.count("\n")
    return TransformationRegionIR(
        region_id=f"region:{root.id}",
        root_loop_id=root.id,
        start_line=root.line,
        end_line=end_line,
        loops=loops,
        target_loop_ids=tuple(loop.id for loop in target_loops),
        preserves_source_order=True,
        rejection_reasons=tuple(dict.fromkeys(reasons)),
    )
