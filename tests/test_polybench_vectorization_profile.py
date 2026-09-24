from types import SimpleNamespace

from Backend.ast.ir import (
    AccessPatternKind,
    AccessType,
    LoopInfo,
    MemoryAccessInfo,
    MemoryRegionInfo,
    MemoryRegionKind,
)
from eval.polybench_vectorization_profile import classify_static, primary_status


def test_profile_detects_overlapping_alias_branch_and_stride() -> None:
    loop = LoopInfo(
        id="x.c:3:1",
        line=3,
        has_branching=True,
        memory_accesses=[
            MemoryAccessInfo(
                variable="out", index_expr="i", memory_region="out", access_type=AccessType.WRITE,
                pattern=AccessPatternKind.SEQUENTIAL,
            ),
            MemoryAccessInfo(
                variable="in", index_expr="2*i", memory_region="in", access_type=AccessType.READ,
                pattern=AccessPatternKind.CONSTANT_STRIDE, stride=2,
            ),
        ],
    )
    function = SimpleNamespace(signature=SimpleNamespace(pointers=[("float*", "out"), ("float*", "in")], floats=[], ints=[], others=[]), memory_regions={
        "out": MemoryRegionInfo(name="out", kind=MemoryRegionKind.POINTER_PARAM),
        "in": MemoryRegionInfo(name="in", kind=MemoryRegionKind.POINTER_PARAM),
    })
    dfg = SimpleNamespace(
        scalar_recurrences={}, scalar_reductions={},
        has_loop_carried=lambda _loop_id: False,
        dependences_for_loop=lambda _loop_id: [],
    )
    assert classify_static(function, loop, dfg) == {"aliasing", "branching", "stride"}


def test_primary_status_prefers_compiler_evidence_then_barrier_order() -> None:
    assert primary_status({"recurrence", "aliasing"}, ["GCC"]) == "already_vectorized"
    assert primary_status({"aliasing", "branching"}, []) == "branching"
    assert primary_status(set(), []) == "static_simd_ready"
