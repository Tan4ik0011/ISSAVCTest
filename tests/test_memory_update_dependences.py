"""Semantic regressions for compound memory updates, not SIMD recipes."""
from pathlib import Path

import pytest

from Backend.analyzer import setup_clang
from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.ast.ir import AccessPatternKind, DependenceKind


def analyze(tmp_path: Path, statement: str):
    setup_clang()
    source = tmp_path / "update.cpp"
    source.write_text("void f(double* a,const double* b,const int* idx,int n,int stride) {"
                      "for(int k=0;k<n;++k){" + statement + "}}", encoding="utf-8")
    function = next(iter(LoopIRExtractor(source).extract().functions.values()))
    graph = DataFlowAnalyzer(function).analyze()
    return function.loops[0], graph


@pytest.mark.parametrize("op", ["+=", "-=", "*=", "/="])
def test_distinct_elements_are_not_reductions(tmp_path, op):
    loop, graph = analyze(tmp_path, f"a[k] {op} 1.25;")
    assert not any(d.kind == DependenceKind.REDUCTION for d in graph.dependences)
    assert not graph.has_loop_carried(loop.id)
    self_edges = [d for d in graph.dependences if d.reason == "elementwise_update"]
    assert self_edges and all(d.kind == DependenceKind.FLOW and d.distance == 0 for d in self_edges)
    assert all(a.pattern != AccessPatternKind.REDUCTION for a in loop.memory_accesses)


@pytest.mark.parametrize("index", ["0", "stride"])
def test_repeated_location_remains_loop_carried(tmp_path, index):
    loop, graph = analyze(tmp_path, f"a[{index}] -= b[k];")
    assert graph.has_loop_carried(loop.id)
    assert any(d.reason == "repeated_location_update" and d.distance == 1 for d in graph.dependences)
    assert not any(d.reduction_op for d in graph.dependences)


@pytest.mark.parametrize("index", ["idx[k]", "k % 2", "k * stride"])
def test_unproved_update_index_is_conservative(tmp_path, index):
    loop, graph = analyze(tmp_path, f"a[{index}] += b[k];")
    assert graph.has_loop_carried(loop.id)
    assert any(d.kind == DependenceKind.UNKNOWN and d.reason == "unproved_update_index" for d in graph.dependences)
    assert not any(d.kind == DependenceKind.REDUCTION for d in graph.dependences)


def test_scalar_reduction_still_retains_its_operator(tmp_path):
    setup_clang()
    source = tmp_path / "scalar.cpp"
    source.write_text("double f(const double* b,int n){double acc=1;for(int k=0;k<n;++k)acc*=b[k];return acc;}")
    function = next(iter(LoopIRExtractor(source).extract().functions.values()))
    graph = DataFlowAnalyzer(function).analyze()
    assert any(d.kind == DependenceKind.REDUCTION and d.is_scalar and d.reduction_op == "*" for d in graph.dependences)
