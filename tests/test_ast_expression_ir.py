"""Regression tests for AST expression IR and example-suite analysis."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from Backend.analysis_pipeline import AnalysisPipeline
from Backend.analyzer import setup_clang
from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.ast.ir import MemoryRegionKind
from Backend.ast.pattern_matcher import PatternMatcher


PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_SOURCES = sorted(
    path
    for path in (PROJECT_ROOT / "examples").rglob("*")
    if path.suffix.lower() in {".c", ".cc", ".cpp", ".cxx"}
)


def _make_source(code: str) -> Path:
    setup_clang()
    with tempfile.NamedTemporaryFile(
        suffix=".cpp", mode="w", delete=False, encoding="utf-8"
    ) as stream:
        stream.write(code)
        return Path(stream.name)


def _extract_first_func(code: str):
    path = _make_source(code)
    loop_ir = LoopIRExtractor(path).extract()
    assert loop_ir is not None and loop_ir.functions
    return next(iter(loop_ir.functions.values()))


def _patterns(code: str) -> tuple[set[str], object]:
    func_ir = _extract_first_func(code)
    dfg = DataFlowAnalyzer(func_ir).analyze()
    matches = PatternMatcher(func_ir, dfg).match_all()
    return {item.pattern_name for item in matches if item.matched}, func_ir


class TestExpressionIR:
    def test_index_normalization_marks_affine_indirect_and_non_affine(self):
        code = """void f(double* a, double* b, double* c, double* d, double* e,
                         int* perm, int n, int width, int j) {
            for (int i = 0; i < n; ++i) {
                a[i + 1] = b[3 + 2 * i] + c[i * width + j] + d[perm[i]] + e[i % n];
            }
        }"""
        func_ir = _extract_first_func(code)
        loop = func_ir.loops[0]
        by_var = {access.variable: access for access in loop.memory_accesses}

        assert by_var["a"].normalized_index == "i + 1"
        assert by_var["a"].is_affine_index
        assert by_var["a"].affine.terms == {"i": "1"}
        assert by_var["b"].normalized_index == "2 * i + 3"
        assert by_var["b"].affine.terms == {"i": "2"}
        assert by_var["c"].normalized_index == "width * i + j"
        assert by_var["c"].leading_dim == "width"
        assert by_var["d"].has_indirect_index
        assert by_var["e"].has_non_affine_index

    def test_scalar_assignment_sum_reduction_uses_expression_tree(self):
        names, func_ir = _patterns(
            """double sum_assign(double* a, int n) {
                double s = 0.0;
                for (int i = 0; i < n; ++i) { s = s + a[i]; }
                return s;
            }"""
        )
        update = func_ir.loops[0].scalar_updates[0]
        assert update.rhs.root is not None
        assert update.reduction_op == "+"
        assert "sum_reduction" in names

    def test_scalar_assignment_dot_product_uses_expression_tree(self):
        names, func_ir = _patterns(
            """double dot_assign(double* a, double* b, int n) {
                double s = 0.0;
                for (int i = 0; i < n; ++i) { s = s + a[i] * b[i]; }
                return s;
            }"""
        )
        assert func_ir.loops[0].scalar_updates[0].reduction_op == "+"
        assert "dot_product" in names

    def test_scalar_min_max_reductions_from_ast_shapes(self):
        names, func_ir = _patterns(
            """double minmax(double* a, int n) {
                double lo = a[0];
                double hi = a[0];
                for (int i = 1; i < n; ++i) {
                    lo = lo < a[i] ? lo : a[i];
                    if (a[i] > hi) { hi = a[i]; }
                }
                return lo + hi;
            }"""
        )
        ops = {item.target: item.reduction_op for item in func_ir.loops[0].scalar_updates}
        assert ops["lo"] == "min"
        assert ops["hi"] == "max"
        assert {"min_reduction", "max_reduction"} & names


class TestScalarSSALite:
    def test_true_scalar_reduction_does_not_count_as_blocking_loop_carried(self):
        func_ir = _extract_first_func(
            """double sum(double* a, int n) {
                double s = 0.0;
                for (int i = 0; i < n; ++i) { s += a[i]; }
                return s;
            }"""
        )
        dfg = DataFlowAnalyzer(func_ir).analyze()
        loop = func_ir.loops[0]
        update = loop.scalar_updates[0]

        assert update.is_true_reduction
        assert dfg.scalar_reductions[loop.id][0].target == "s"
        assert not dfg.has_loop_carried(loop.id)

    def test_scalar_temporary_written_to_memory_is_not_reduction(self):
        names, func_ir = _patterns(
            """void prefix(double* out, double* a, int n) {
                double tmp = 0.0;
                for (int i = 0; i < n; ++i) {
                    tmp = tmp + a[i];
                    out[i] = tmp;
                }
            }"""
        )
        dfg = DataFlowAnalyzer(func_ir).analyze()
        loop = func_ir.loops[0]
        update = loop.scalar_updates[0]

        assert update.reduction_op == "+"
        assert not update.is_true_reduction
        assert update.escapes_to_memory
        assert update.blocking_reason == "scalar_used_by_memory_write"
        assert dfg.has_loop_carried(loop.id)
        assert "sum_reduction" not in names
        assert "recurrence" in names

    def test_per_loop_dfg_keeps_independent_loop_unblocked(self):
        func_ir = _extract_first_func(
            """void two_loops(double* a, double* b, int n) {
                for (int i = 1; i < n; ++i) { a[i] = a[i - 1] + 1.0; }
                for (int j = 0; j < n; ++j) { b[j] = a[j]; }
            }"""
        )
        dfg = DataFlowAnalyzer(func_ir).analyze()
        rec_loop, copy_loop = func_ir.loops

        assert dfg.has_loop_carried()
        assert dfg.has_loop_carried(rec_loop.id)
        assert not dfg.has_loop_carried(copy_loop.id)
        assert dfg.dependences_for_loop(rec_loop.id)
        assert dfg.nodes_for_loop(copy_loop.id)


class TestMemoryRegionsAndAlias:
    def test_pointer_params_without_restrict_keep_possible_alias_dependence(self):
        func_ir = _extract_first_func(
            """void possible_alias(double* a, double* b, int n) {
                for (int i = 1; i < n; ++i) {
                    a[i] = b[i - 1] + 1.0;
                }
            }"""
        )
        dfg = DataFlowAnalyzer(func_ir).analyze()
        loop = func_ir.loops[0]
        deps = dfg.dependences_for_loop(loop.id)

        assert dfg.has_loop_carried(loop.id)
        assert any(
            dep.reason == "possible_pointer_param_alias" and dep.distance == 1
            for dep in deps
        )

    def test_restrict_pointer_params_remove_false_loop_carried_alias(self):
        func_ir = _extract_first_func(
            """void no_alias(double* __restrict a, double* __restrict b, int n) {
                for (int i = 1; i < n; ++i) {
                    a[i] = b[i - 1] + 1.0;
                }
            }"""
        )
        dfg = DataFlowAnalyzer(func_ir).analyze()
        loop = func_ir.loops[0]
        by_region = func_ir.memory_regions

        assert by_region["a"].kind == MemoryRegionKind.POINTER_PARAM
        assert by_region["b"].kind == MemoryRegionKind.POINTER_PARAM
        assert by_region["a"].is_restrict
        assert by_region["b"].is_restrict
        assert not dfg.has_loop_carried(loop.id)
        assert {access.memory_region for access in loop.memory_accesses} == {"a", "b"}

    def test_local_buffers_are_separate_memory_regions(self):
        func_ir = _extract_first_func(
            """void local_buffers(int n) {
                double left[128];
                double right[128];
                for (int i = 1; i < n; ++i) {
                    left[i] = right[i - 1] + 1.0;
                }
            }"""
        )
        dfg = DataFlowAnalyzer(func_ir).analyze()
        loop = func_ir.loops[0]
        by_region = func_ir.memory_regions
        by_var = {access.variable: access for access in loop.memory_accesses}

        assert by_region["left"].kind == MemoryRegionKind.LOCAL_BUFFER
        assert by_region["right"].kind == MemoryRegionKind.LOCAL_BUFFER
        assert by_region["left"].extent_expr == "128"
        assert by_var["left"].offset_range == ("1", "n - 1")
        assert by_var["left"].memory_region == "left"
        assert not dfg.has_loop_carried(loop.id)


@pytest.mark.integration
@pytest.mark.parametrize(
    "example_path",
    EXAMPLE_SOURCES,
    ids=lambda path: str(path.relative_to(PROJECT_ROOT)),
)
def test_examples_analyze_end_to_end(example_path: Path):
    setup_clang()
    result = AnalysisPipeline().analyze(example_path, annotate=True, mode="annotate")
    assert result.annotated_code
    assert isinstance(result.issues, list)
    assert isinstance(result.alignment_properties, list)
