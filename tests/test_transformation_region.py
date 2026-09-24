from Backend.ast.ir import FunctionIR, LoopInfo, Signature
from Backend.transformation_region import build_transformation_region


def _function_with_region(*, second_leaf: bool = False, branching: bool = False) -> FunctionIR:
    root = LoopInfo(id="x.c:10:1", induction_var="t", line=10)
    first = LoopInfo(
        id="x.c:11:3", parent_id=root.id, induction_var="i", line=11,
        memory_accesses=[object()], has_branching=branching,
    )
    root.nested.append(first)
    loops = {root.id: root, first.id: first}
    if second_leaf:
        second = LoopInfo(
            id="x.c:14:3", parent_id=root.id, induction_var="i", line=14,
            memory_accesses=[object()],
        )
        root.nested.append(second)
        loops[second.id] = second
    return FunctionIR(
        signature=Signature(name="kernel"), loops=[root], loop_map=loops,
    )


def test_single_leaf_region_is_directly_lowerable_shape() -> None:
    function = _function_with_region()
    region = build_transformation_region(function, "x.c:10:1")

    assert region.structurally_valid
    assert region.target_loop_ids == ("x.c:11:3",)
    assert region.lowering_mode == "single_loop"
    assert region.preserves_source_order


def test_multiple_leaf_loops_preserve_order_for_future_plan_sequence() -> None:
    function = _function_with_region(second_leaf=True)
    region = build_transformation_region(function, "x.c:10:1")

    assert region.structurally_valid
    assert region.target_loop_ids == ("x.c:11:3", "x.c:14:3")
    assert region.lowering_mode == "ordered_loop_sequence"


def test_branching_leaf_is_rejected_for_elementwise_region() -> None:
    function = _function_with_region(branching=True)
    region = build_transformation_region(function, "x.c:10:1")

    assert not region.structurally_valid
    assert region.rejection_reasons == ("branching:x.c:11:3",)
