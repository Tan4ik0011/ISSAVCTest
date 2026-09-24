"""Tests for call graph module (пункт 1)."""

import tempfile
from pathlib import Path

from Backend.ast.ir import FunctionIR, LoopIR, Signature
from Backend.ast.call_graph import (
    build_call_graph,
    call_graph_to_facts,
    CallGraph,
    CallGraphNode,
)


def _make_loop_ir(functions: dict[str, FunctionIR]) -> LoopIR:
    """Helper to build a LoopIR with the given functions."""
    return LoopIR(functions=functions)


def _make_func_ir(name: str, source: str = "", loops: int = 0, pointers: int = 0) -> FunctionIR:
    """Helper to build a minimal FunctionIR."""
    sig = Signature(name=name, pointers=[("double*", f"p{i}") for i in range(pointers)])
    return FunctionIR(
        signature=sig,
        source_text=source,
        loops=[f"loop_{name}_{i}" for i in range(loops)],  # simplified
    )


class TestCallGraphBuild:

    def test_empty_loop_ir(self):
        """build_call_graph handles empty LoopIR."""
        loop_ir = _make_loop_ir({})
        cg = build_call_graph(loop_ir)
        assert isinstance(cg, CallGraph)
        assert len(cg.nodes) == 0
        assert cg.entry_points == []
        assert cg.leaf_kernels == []

    def test_single_function_no_calls(self):
        """Single function with no calls to other known functions."""
        func = _make_func_ir("kernel", "for (int i = 0; i < n; ++i) { a[i] = b[i]; }", loops=1, pointers=2)
        loop_ir = _make_loop_ir({"kernel": func})
        cg = build_call_graph(loop_ir)
        assert len(cg.nodes) == 1
        assert "kernel" in cg.nodes
        assert cg.nodes["kernel"].calls == set()
        assert cg.nodes["kernel"].called_by == set()

    def test_driver_calls_kernel(self):
        """Driver calls kernel — driver_kernel_pattern detected."""
        kernel_func = _make_func_ir(
            "compute_kernel",
            "for (int i = 0; i < n; ++i) { a[i] = b[i] * c; }",
            loops=1, pointers=2,
        )
        driver_func = _make_func_ir(
            "driver",
            source="void driver() { compute_kernel(a, b, c, n); }",
            loops=0, pointers=0,
        )
        loop_ir = _make_loop_ir({"driver": driver_func, "compute_kernel": kernel_func})
        cg = build_call_graph(loop_ir)
        assert "driver" in cg.nodes
        assert "compute_kernel" in cg.nodes
        assert "compute_kernel" in cg.nodes["driver"].calls
        assert "driver" in cg.nodes["compute_kernel"].called_by

    def test_leaf_kernel_property(self):
        """leaf_kernels returns functions with loops but no calls."""
        kernel = _make_func_ir("kernel", "for (int i=0;;) { a[i]; }", loops=1, pointers=1)
        loop_ir = _make_loop_ir({"kernel": kernel})
        cg = build_call_graph(loop_ir)
        leaves = cg.leaf_kernels
        assert len(leaves) == 1
        assert leaves[0].name == "kernel"

    def test_entry_point_property(self):
        """entry_points returns functions not called by anyone."""
        func_a = _make_func_ir("func_a", "func_b();", loops=0)
        func_b = _make_func_ir("func_b", "for (;;) {}", loops=1)
        loop_ir = _make_loop_ir({"func_a": func_a, "func_b": func_b})
        cg = build_call_graph(loop_ir)
        entries = cg.entry_points
        names = {e.name for e in entries}
        assert "func_a" in names  # not called by anyone
        assert "func_b" not in names  # called by func_a

    def test_detect_driver_kernel_pattern(self):
        """detect_driver_kernel_pattern returns correct pairs."""
        kernel = _make_func_ir("kern", "for (;;) {}", loops=1)
        driver = _make_func_ir("drv", "kern();", loops=0)
        loop_ir = _make_loop_ir({"drv": driver, "kern": kernel})
        cg = build_call_graph(loop_ir)
        pairs = cg.detect_driver_kernel_pattern()
        assert ("drv", "kern") in pairs


class TestCallGraphFacts:

    def test_driver_kernel_fact(self):
        """call_graph_to_facts produces driver_kernel_pattern fact."""
        kernel = _make_func_ir("kern", "for (;;) {}", loops=1)
        driver = _make_func_ir("drv", "kern();", loops=0)
        loop_ir = _make_loop_ir({"drv": driver, "kern": kernel})
        cg = build_call_graph(loop_ir)
        facts = call_graph_to_facts(cg)
        fact_types = {f["fact"] for f in facts}
        assert "driver_kernel_pattern" in fact_types

    def test_leaf_kernel_fact(self):
        """call_graph_to_facts produces leaf_kernel fact."""
        kernel = _make_func_ir("kern", "for (;;) {}", loops=1)
        loop_ir = _make_loop_ir({"kern": kernel})
        cg = build_call_graph(loop_ir)
        facts = call_graph_to_facts(cg)
        fact_types = {f["fact"] for f in facts}
        assert "leaf_kernel" in fact_types

    def test_entry_point_fact(self):
        """call_graph_to_facts produces entry_point fact."""
        func = _make_func_ir("api_func", "", loops=0)
        loop_ir = _make_loop_ir({"api_func": func})
        cg = build_call_graph(loop_ir)
        facts = call_graph_to_facts(cg)
        fact_types = {f["fact"] for f in facts}
        assert "entry_point" in fact_types

    def test_facts_have_required_keys(self):
        """Each fact dict has fact, attributes, confidence, source."""
        kernel = _make_func_ir("kern", "for (;;) {}", loops=1)
        loop_ir = _make_loop_ir({"kern": kernel})
        cg = build_call_graph(loop_ir)
        facts = call_graph_to_facts(cg)
        for f in facts:
            assert "fact" in f, f"Missing 'fact' in {f}"
            assert "attributes" in f, f"Missing 'attributes' in {f}"
            assert "confidence" in f, f"Missing 'confidence' in {f}"
            assert "source" in f, f"Missing 'source' in {f}"
