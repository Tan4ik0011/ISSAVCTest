import pytest
from Backend.egunov_metrics import (
    VectorMetrics, MemoryGroup, compare_vector_metrics,
    estimate_memory_metrics, alignment_cycle,
)


def test_equations_and_evidence():
    a = VectorMetrics(8, 2, 10, 20, provenance="compiler dump")
    b = VectorMetrics(8, 1, 2, 20, provenance="compiler dump")
    delta = compare_vector_metrics(a, b)
    assert a.potential_speedup == 4
    assert a.unaligned_fraction == .5
    assert delta.potential_speedup_gain == 2
    assert delta.unaligned_fraction_reduction == 5
    assert delta.decision == "worth_measuring"


def test_missing_and_zero_are_not_invented_wins():
    assert compare_vector_metrics(VectorMetrics(), VectorMetrics()).decision == "insufficient_metric_evidence"
    assert VectorMetrics(0, 0, 0, 0).to_dict()["SPV"] is None
    assert VectorMetrics(0, 0, 0, 0).to_dict()["U"] is None
    all_aligned = compare_vector_metrics(VectorMetrics(8, 2, 10, 20), VectorMetrics(8, 2, 0, 20))
    assert all_aligned.unaligned_fraction_reduction is None
    assert all_aligned.alignment_change == "all_accesses_aligned"
    assert all_aligned.decision == "worth_measuring"


def test_regression_and_mixed_units():
    assert compare_vector_metrics(VectorMetrics(8, 2, 0, 20), VectorMetrics(8, 4, 4, 20)).decision == "metric_regression"
    with pytest.raises(ValueError):
        compare_vector_metrics(VectorMetrics(8, 2), VectorMetrics(8, 2, evidence="operation_count_model"))
    with pytest.raises(ValueError):
        VectorMetrics(unaligned_accesses=3, total_vector_accesses=2)
    with pytest.raises(ValueError):
        VectorMetrics(scalar_cost=float("nan"))


def test_memory_model_and_empty_work():
    m = estimate_memory_metrics((MemoryGroup(100, .25), MemoryGroup(20, 1)),
                               arithmetic_operations=50, operation_time=2, memory_time=10, cache_time=1)
    assert m["N_MEM"] == 45 and m["N_CACHE"] == 75
    assert m["P"] == .375 and m["T_M"] == 525 and m["T_P"] == 625
    assert estimate_memory_metrics((), arithmetic_operations=0, operation_time=1, memory_time=1, cache_time=1)["P"] is None


@pytest.mark.parametrize("stride,period", [(12,1),(10,2),(11,4)])
def test_alignment_period_and_partial_rows(stride, period):
    g = alignment_cycle(element_bytes=8, vector_bytes=32, row_stride_elements=stride,
                        rows=7, length=9, matrix_offset_bytes=0, vector_offset_bytes=0)
    assert g["alignment_period"] == period
    assert g["required_leading_vectors"] == period
    assert g["scalar_tail_per_row"] == 1
    assert g["baseline_N_T"] == 28
    assert g["mvv_legality_proven"] is False
    assert g["speedup_confirmed"] is False


def test_empty_geometry_and_different_pointer_alignment():
    for rows, length in ((0,10),(5,0),(0,0)):
        g = alignment_cycle(element_bytes=4, vector_bytes=32, row_stride_elements=13,
                            rows=rows, length=length, matrix_offset_bytes=4, vector_offset_bytes=0)
        assert g["baseline_U"] is None and g["mvv_geometry_candidate"] is False
    g = alignment_cycle(element_bytes=8, vector_bytes=32, row_stride_elements=12,
                        rows=3, length=8, matrix_offset_bytes=8, vector_offset_bytes=0)
    assert g["baseline_U"] == .5 and g["different_alignment"]
