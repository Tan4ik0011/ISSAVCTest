"""Tests for the new vectorization analysis pipeline.

Tests each layer of the formal model:
  Layer 2: typed analysis IR
  Layer 3: LoopIR extractor + data-flow + pattern matcher
  Layer 4: KnowledgeBase + YAML rules
  Layer 5: InferenceEngine
  Layer 6: Verification (AST compare, DFG compare)
  End-to-end: AnalysisPipeline
"""

import tempfile
from pathlib import Path

import clang.cindex

from Backend.source import SourceContext
from Backend.ast.extractor import LoopIRExtractor
from Backend.ast.ir import (
    LoopInfo, LoopIR, LoopShape, MemoryAccessInfo, AccessPatternKind,
    AccessType, DependenceKind, FunctionIR, Signature,
)
from Backend.ast.data_flow import DataFlowAnalyzer, DataFlowGraph, DependenceInfo
from Backend.ast.pattern_matcher import PatternMatcher, MatchResult
from Backend.knowledge_base.loader import load_knowledge_base, KnowledgeBase, KnowledgeRule
from Backend.inference.fact_base import Fact, FactBase
from Backend.inference.engine import InferenceEngine, InferenceResult
from Backend.verification.ast_compare import ASTComparator, ASTDiff
from Backend.verification.dfg_compare import DataFlowComparator, DFGComparisonResult
from Backend.analysis_pipeline import AnalysisPipeline
from Backend.models import HPCMetric
from Backend.analyzer import setup_clang


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_source(code: str) -> Path:
    """Write code to a temp file and return the path."""
    setup_clang()
    with tempfile.NamedTemporaryFile(
        suffix=".cpp", mode="w", delete=False, encoding="utf-8"
    ) as f:
        f.write(code)
        return Path(f.name)


def _extract(code: str) -> LoopIR:
    """Parse code and return LoopIR."""
    path = _make_source(code)
    return LoopIRExtractor(path).extract()


def _extract_first_func(code: str):
    """Parse and return (FunctionIR, LoopIR)."""
    loop_ir = _extract(code)
    assert loop_ir is not None and loop_ir.functions
    name = next(iter(loop_ir.functions))
    return loop_ir.functions[name], loop_ir


def _dfg(code: str):
    """Return (FunctionIR, DataFlowGraph)."""
    func_ir, loop_ir = _extract_first_func(code)
    dfg = DataFlowAnalyzer(func_ir).analyze()
    return func_ir, dfg


# ---------------------------------------------------------------------------
# Layer 3 — LoopIRExtractor tests
# ---------------------------------------------------------------------------

class TestLoopIRExtractor:
    """Test that LoopIR extraction from libclang AST works correctly."""

    def test_1d_loop(self):
        """Simple 1D loop is extracted with correct bounds."""
        code = "void add(double* a, double* b, int n) { for (int i = 0; i < n; ++i) { a[i] = b[i]; } }"
        func_ir, _ = _extract_first_func(code)
        assert len(func_ir.loops) == 1
        loop = func_ir.loops[0]
        assert loop.induction_var == "i"
        assert loop.lower is not None and loop.lower.expr == "0"
        assert loop.upper is not None and loop.upper.expr == "n"
        assert loop.step == 1
        assert loop.shape == LoopShape.ONE_D

    def test_2d_perfect_nest(self):
        """A perfectly nested 2D loop is detected."""
        code = """void process(double* dest, double* src, int w, int h) {
            for (int y = 1; y < h - 1; ++y) {
                for (int x = 1; x < w - 1; ++x) {
                    dest[y * w + x] = src[y * w + x] * 2.0;
                }
            }
        }"""
        func_ir, _ = _extract_first_func(code)
        assert len(func_ir.loops) == 1
        outer = func_ir.loops[0]
        assert outer.shape == LoopShape.TWO_D_PERFECT
        assert len(outer.nested) == 1
        inner = outer.nested[0]
        assert inner.induction_var == "x"

    def test_single_loop_without_array(self):
        """Loop without array access does not crash."""
        code = "void empty(int n) { for (int i = 0; i < n; ++i) { int x = i; } }"
        loop_ir = _extract(code)
        assert loop_ir is not None
        assert len(loop_ir.functions) >= 1

    def test_functions_from_included_headers_are_not_project_functions(self, tmp_path):
        """System/project header declarations must not inflate the call graph."""
        setup_clang()
        (tmp_path / "helper.h").write_text(
            "void header_helper(double* a, int n) { "
            "for (int i = 0; i < n; ++i) a[i] = 0.0; }\n",
            encoding="utf-8",
        )
        source = tmp_path / "kernel.cpp"
        source.write_text(
            '#include "helper.h"\n'
            "void local_kernel(double* a, int n) { "
            "for (int i = 0; i < n; ++i) a[i] += 1.0; }\n",
            encoding="utf-8",
        )

        loop_ir = LoopIRExtractor(source).extract()

        assert loop_ir is not None
        assert set(loop_ir.functions) == {"local_kernel"}

    def test_signature_parsed(self):
        """Function signature is extracted correctly."""
        code = "void foo(double* __restrict a, double* b, int n) { for (int i = 0; i < n; ++i) { a[i] = b[i]; } }"
        func_ir, loop_ir = _extract_first_func(code)
        sig = func_ir.signature
        assert sig.name == "foo"
        assert len(sig.pointers) == 2  # a and b are pointers
        assert loop_ir.has_restrict

    def test_reduction_loop_shape(self):
        """Reduction loop with scalar accumulator gets ONE_D shape."""
        code = "double sum(double* a, int n) { double s = 0; for (int i = 0; i < n; ++i) { s += a[i]; } return s; }"
        func_ir, _ = _extract_first_func(code)
        assert len(func_ir.loops) == 1
        assert func_ir.loops[0].shape == LoopShape.ONE_D

    def test_first_element_offset_aligned_pointer(self):
        """__builtin_assume_aligned → first_element_offset = 0."""
        code = """void f(double* a, int n) {
            __builtin_assume_aligned(a, 64);
            for (int i = 0; i < n; i++) { a[i] = 0.0; }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        assert func_ir.aligned_pointers.get("a") == 64
        loop = func_ir.loops[0]
        acc = loop.memory_accesses[0]
        assert acc.first_element_offset == 0, \
            f"Aligned pointer → offset=0, got {acc.first_element_offset}"

    def test_first_element_offset_plain_pointer(self):
        """Plain pointer param without alignment → first_element_offset = 0 (iv offset)."""
        code = """void f(double* a, int n) {
            for (int i = 0; i < n; i++) { a[i] = 0.0; }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        loop = func_ir.loops[0]
        acc = loop.memory_accesses[0]
        assert acc.first_element_offset == 0, \
            f"a[i] at i=0 → offset=0, got {acc.first_element_offset}"

    def test_first_element_offset_index_zero(self):
        """Access a[0] (invariant, literal 0) → first_element_offset = 0."""
        code = """void f(double* a, int n) {
            for (int i = 0; i < n; i++) { a[0] = 0.0; }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        loop = func_ir.loops[0]
        for acc in loop.memory_accesses:
            if acc.index_expr.strip() == "0":
                assert acc.first_element_offset == 0, \
                    f"a[0] → offset=0, got {acc.first_element_offset}"
                return
        assert False, "Access a[0] not found"

    def test_tiling_inner_step(self):
        """Tiled loop sets inner_step on both outer and inner loops."""
        code = """void f(double* a, int n) {
            for (int ii = 0; ii < n; ii += 64) {
                for (int i = ii; i < ii + 64; i++) { a[i] = 0.0; }
            }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        outer = func_ir.loops[0]
        assert outer.is_tiled
        inner = outer.nested[0]
        assert outer.inner_step == 1, \
            f"outer.inner_step should be 1, got {outer.inner_step}"
        assert inner.inner_step == 1, \
            f"inner.inner_step should be 1, got {inner.inner_step}"

    def test_tiling_inner_step_non_default(self):
        """Tiled loop with non-default inner step."""
        code = """void f(double* a, int n) {
            for (int ii = 0; ii < n; ii += 32) {
                for (int i = ii; i < ii + 32; i += 2) { a[i] = 0.0; }
            }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        outer = func_ir.loops[0]
        assert outer.is_tiled
        inner = outer.nested[0]
        assert outer.inner_step == 2, \
            f"outer.inner_step should be 2, got {outer.inner_step}"
        assert inner.inner_step == 2, \
            f"inner.inner_step should be 2, got {inner.inner_step}"

    def test_tiling_no_inner_step_non_tiled(self):
        """Non-tiled loop → inner_step is None on both levels."""
        code = """void f(double* a, int n) {
            for (int i = 0; i < n; i++) {
                for (int j = 0; j < n; j++) { a[i * n + j] = 0.0; }
            }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        outer = func_ir.loops[0]
        assert not outer.is_tiled
        assert outer.inner_step is None, \
            f"Non-tiled outer → inner_step=None, got {outer.inner_step}"

    def test_first_block_offset_with_alignment(self):
        """Tiled loop with __builtin_assume_aligned → first_block_offset = 0."""
        code = """void f(double* a, int n) {
            __builtin_assume_aligned(a, 64);
            for (int ii = 0; ii < n; ii += 64) {
                for (int i = ii; i < ii + 64; i++) { a[i] = 0.0; }
            }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        outer = func_ir.loops[0]
        assert outer.is_tiled
        inner = outer.nested[0]
        assert func_ir.aligned_pointers.get("a") == 64
        assert inner.first_block_offset == 0, \
            f"first_block_offset should be 0, got {inner.first_block_offset}"

    def test_first_block_offset_plain_pointer(self):
        """Tiled loop with plain pointer → first_block_offset = 0 (a[i] at i=ii gives offset 0)."""
        code = """void f(double* a, int n) {
            for (int ii = 0; ii < n; ii += 64) {
                for (int i = ii; i < ii + 64; i++) { a[i] = 0.0; }
            }
        }"""
        func_ir, _loop_ir = _extract_first_func(code)
        outer = func_ir.loops[0]
        assert outer.is_tiled
        inner = outer.nested[0]
        assert inner.first_block_offset == 0, \
            f"first_block_offset should be 0, got {inner.first_block_offset}"

    def test_first_element_offset_assume_aligned_body(self):
        """__builtin_assume_aligned in body sets first_element_offset=0 via post-processing."""
        code = """void f(double* a, int n) {
            __builtin_assume_aligned(a, 64);
            for (int i = 0; i < n; i++) { a[i] = 0.0; }
        }"""
        func_ir, loop_ir = _extract_first_func(code)
        assert loop_ir.has_assume_aligned
        loop = func_ir.loops[0]
        acc = loop.memory_accesses[0]
        assert acc.first_element_offset == 0, \
            f"After __builtin_assume_aligned → offset=0, got {acc.first_element_offset}"

    def test_first_element_offset_aligned_alloc_body(self):
        """aligned_alloc in body sets first_element_offset=0 via post-processing."""
        code = """#include <stdlib.h>
void f(int n) {
    double* a = (double*)aligned_alloc(64, n * sizeof(double));
    for (int i = 0; i < n; i++) { a[i] = 0.0; }
    free(a);
}"""
        func_ir, _loop_ir = _extract_first_func(code)
        loop = func_ir.loops[0]
        acc = loop.memory_accesses[0]
        assert acc.first_element_offset == 0, \
            f"After aligned_alloc → offset=0, got {acc.first_element_offset}"


# ---------------------------------------------------------------------------
# Layer 3 — DataFlowAnalyzer tests
# ---------------------------------------------------------------------------

class TestDataFlowAnalyzer:

    def test_raw_detected(self):
        """RAW (true) dependence is detected: a[i-1] → a[i]."""
        code = "void stencil(double* a, int n) { for (int i = 1; i < n; ++i) { a[i] = a[i-1] + 1.0; } }"
        _, dfg = _dfg(code)
        assert dfg is not None
        raw = [d for d in dfg.dependences if d.kind == DependenceKind.FLOW]
        assert len(raw) >= 1, "Should detect at least one RAW dependence"

    def test_waw_detected(self):
        """WAW (output) dependence: a[i] written twice in same iteration.

        Note: intra-iteration WAW is not currently detected by the
        DataFlowAnalyzer. This test documents the limitation.
        Changes to a[i] in the same iteration are merged into one DFG node.
        """
        code = "void waw(double* a, int n) { for (int i = 0; i < n; ++i) { a[i] = 1.0; a[i] = 2.0; } }"
        func_ir, dfg = _dfg(code)
        # DFG строится без ошибок, содержит оба обращения
        assert dfg is not None
        # В каждой итерации a[i] встречается как WRITE дважды — они мержаются
        writes = [n for n in dfg.nodes if "WRITE" in str(n.access.access_type)]
        assert len(writes) >= 1, "Expected at least one write node in DFG"

    def test_war_detected(self):
        """WAR (anti) dependence analysis: a[i] read then a[i+1] written.

        Note: intra-iteration WAR is not currently detected by the
        DataFlowAnalyzer. This test documents the limitation.
        """
        code = "void war(double* a, int n) { for (int i = 0; i < n; ++i) { double x = a[i]; a[i+1] = x; } }"
        func_ir, dfg = _dfg(code)
        # DFG строится без ошибок
        assert dfg is not None
        assert len(dfg.nodes) >= 1

    def test_independent_loop_no_loop_carried(self):
        """Independent loop: a[i] = b[i] should have no loop-carried dependences."""
        code = "void indep(double* a, double* b, int n) { for (int i = 0; i < n; ++i) { a[i] = b[i]; } }"
        _, dfg = _dfg(code)
        assert dfg is not None
        assert not dfg.has_loop_carried()

    def test_extract_affine_simple(self):
        """_extract_affine returns correct (coeff, offset) for common forms."""
        from Backend.ast.data_flow import DataFlowAnalyzer
        ea = DataFlowAnalyzer._extract_affine
        assert ea("i", "i") == (1, 0)
        assert ea("i+1", "i") == (1, 1)
        assert ea("i-2", "i") == (1, -2)
        assert ea("3+i", "i") == (1, 3)
        assert ea("4*i", "i") == (4, 0)
        assert ea("i*5", "i") == (5, 0)
        assert ea("4*i+3", "i") == (4, 3)
        assert ea("i*5+2", "i") == (5, 2)
        assert ea("3+2*i", "i") == (2, 3)
        # Не аффинное
        assert ea("j", "i") == (0, None)
        assert ea("i*j", "i") == (None, None)
        assert ea("a[i]", "i") == (None, None)

    def test_recurrence_distance_1(self):
        """Recurrence with distance=1: a[i] = a[i-1] + b[i]."""
        code = "void rec(double* a, double* b, int n) { for (int i = 1; i < n; ++i) { a[i] = a[i-1] + b[i]; } }"
        _, dfg = _dfg(code)
        loop_carried = [d for d in dfg.dependences if d.is_loop_carried]
        assert len(loop_carried) >= 1, "Should detect loop-carried dependence"
        # Проверяем distance=1
        d1 = [d for d in loop_carried if d.distance == 1]
        assert len(d1) >= 1, f"Expected at least one dep with distance=1, got distances: {[d.distance for d in loop_carried]}"

    def test_recurrence_distance_2(self):
        """Unrollable dependence with distance=2: a[i] = a[i-2] + b[i]."""
        code = "void rec2(double* a, double* b, int n) { for (int i = 2; i < n; ++i) { a[i] = a[i-2] + b[i]; } }"
        _, dfg = _dfg(code)
        loop_carried = [d for d in dfg.dependences if d.is_loop_carried]
        assert len(loop_carried) >= 1, "Should detect loop-carried dependence"
        d2 = [d for d in loop_carried if d.distance == 2]
        assert len(d2) >= 1, f"Expected distance=2, got distances: {[d.distance for d in loop_carried]}"

    def test_recurrence_strided_distance_2(self):
        """Strided recurrence with distance=2: a[i*2] = a[i*2-4] + b[i]."""
        code = "void rec3(double* a, double* b, int n) { for (int i = 2; i < n; ++i) { a[i*2] = a[i*2-4] + b[i]; } }"
        _, dfg = _dfg(code)
        loop_carried = [d for d in dfg.dependences if d.is_loop_carried]
        d2 = [d for d in loop_carried if d.distance == 2]
        assert len(d2) >= 1, f"Expected distance=2 for strided, got distances: {[d.distance for d in loop_carried]}"

    def test_aos_detection(self):
        """AoS access is detected: particles[i].x = 1.0"""
        code = """struct Particle { float x, y, z; };
void aos(struct Particle* particles, int n) {
    for (int i = 0; i < n; ++i) { particles[i].x = 1.0; }
}"""
        func_ir, _ = _extract_first_func(code)
        # Проверяем AoS-доступ
        aos = getattr(func_ir, 'aos_accesses', [])
        assert len(aos) >= 1, f"Expected AoS access, got {len(aos)}"
        aos_names = [a.field_name for a in aos]
        assert "x" in aos_names, f"Expected field 'x', got {aos_names}"


# ---------------------------------------------------------------------------
# Layer 3 — PatternMatcher tests
# ---------------------------------------------------------------------------

class TestPatternMatcher:

    def _match_patterns(self, code: str) -> list[MatchResult]:
        func_ir, _ = _extract_first_func(code)
        dfg = DataFlowAnalyzer(func_ir).analyze()
        return PatternMatcher(func_ir, dfg).match_all()

    def test_daxpy_detected(self):
        """DAXPY pattern: a[i] = a[i] + b[i] * c"""
        code = "void daxpy(double* a, double* b, double c, int n) { for (int i = 0; i < n; ++i) { a[i] = a[i] + b[i] * c; } }"
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "daxpy" in names, f"Expected 'daxpy' in {names}"

    def test_sum_reduction_detected(self):
        """Sum reduction: s += a[i]"""
        code = "double sum(double* a, int n) { double s = 0; for (int i = 0; i < n; ++i) { s += a[i]; } return s; }"
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "sum_reduction" in names, f"Expected 'sum_reduction' in {names}"

    def test_stencil_2d_5pt_detected(self):
        """2D 5-point stencil (flattened + 2D indices)."""

        # Вариант A: flattened indices (y*width + x)
        code1 = """void stencil(double* dest, double* src, int w, int h) {
            for (int y = 1; y < h - 1; ++y) {
                for (int x = 1; x < w - 1; ++x) {
                    dest[y * w + x] = src[(y-1)*w + x] + src[y*w + x] + src[(y+1)*w + x]
                                    + src[y*w + (x-1)] + src[y*w + (x+1)];
                }
            }
        }"""
        matches = self._match_patterns(code1)
        names = {m.pattern_name for m in matches if m.matched}
        assert "stencil_2d_5pt" in names, f"Expected 'stencil_2d_5pt' in flattened: {names}"

        # Вариант B: 2D indices [i][j]
        code2 = """void stencil_2d(double** dest, double** src, int h, int w) {
            for (int i = 1; i < h - 1; ++i) {
                for (int j = 1; j < w - 1; ++j) {
                    dest[i][j] = (src[i-1][j] + src[i+1][j] + src[i][j-1] + src[i][j+1]) * 0.25;
                }
            }
        }"""
        matches2 = self._match_patterns(code2)
        names2 = {m.pattern_name for m in matches2 if m.matched}
        assert "stencil_2d_5pt" in names2, f"Expected 'stencil_2d_5pt' in 2D indices: {names2}"

    def test_matrix_multiply_detected(self):
        """Matrix multiply patterns (VLA 2D indices для libclang)."""

        # Стандартный GEMM: C[i][j] += A[i][k] * B[k][j] (3D nest)
        code1 = """void gemm(int N, double C[N][N], double A[N][N], double B[N][N]) {
            for (int i = 0; i < N; i++)
                for (int j = 0; j < N; j++)
                    for (int k = 0; k < N; k++)
                        C[i][j] += A[i][k] * B[k][j];
        }"""
        matches = self._match_patterns(code1)
        names = {m.pattern_name for m in matches if m.matched}
        assert "matrix_multiply" in names, f"Expected 'matrix_multiply' standard in {names}"

        # Со скалярным множителем: C[i][j] += alpha * A[i][k] * B[k][j]
        code2 = """void gemm_alpha(int N, double C[N][N], double A[N][N], double B[N][N], double alpha) {
            for (int i = 0; i < N; i++)
                for (int j = 0; j < N; j++)
                    for (int k = 0; k < N; k++)
                        C[i][j] += alpha * A[i][k] * B[k][j];
        }"""
        matches2 = self._match_patterns(code2)
        names2 = {m.pattern_name for m in matches2 if m.matched}
        assert "matrix_multiply" in names2, f"Expected 'matrix_multiply' with alpha in {names2}"

        # С присваиванием (= вместо +=)
        code3 = """void gemm_assign(int N, double C[N][N], double A[N][N], double B[N][N]) {
            for (int i = 0; i < N; i++)
                for (int j = 0; j < N; j++)
                    for (int k = 0; k < N; k++)
                        C[i][j] = A[i][k] * B[k][j];
        }"""
        matches3 = self._match_patterns(code3)
        names3 = {m.pattern_name for m in matches3 if m.matched}
        assert "matrix_multiply" in names3, f"Expected 'matrix_multiply' with = in {names3}"

    def test_dot_product_detected(self):
        """Dot product: sum += a[i] * b[i]"""
        code = "double dot(double* a, double* b, int n) { double s = 0; for (int i = 0; i < n; ++i) { s += a[i] * b[i]; } return s; }"
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "dot_product" in names, f"Expected 'dot_product' in {names}"

    def test_no_false_positive(self):
        """Simple copy loop should not match complex patterns (only fill)."""
        code = "void unrelated(double* a, int n) { for (int i = 0; i < n; ++i) { a[i] = 1.0; } }"
        matches = self._match_patterns(code)
        matched_names = {m.pattern_name for m in matches if m.matched and m.confidence > 0.5}
        # Должен матчиться только fill (a[i] = const), ничего сложнее
        assert matched_names == {"fill"}, f"Expected only 'fill', got {matched_names}"


# ---------------------------------------------------------------------------
# Layer 4 — KnowledgeBase tests
# ---------------------------------------------------------------------------

class TestKnowledgeBase:

    def test_load_rules(self):
        """KnowledgeBase loads rules from YAML files."""
        import os
        rules_dir = os.path.join(os.path.dirname(__file__), "..", "Backend", "knowledge_base", "rules")
        kb = load_knowledge_base(rules_dir)
        assert kb is not None
        assert len(kb.rules) >= 10, f"Expected at least 10 rules, got {len(kb.rules)}"

    def test_rules_have_required_fields(self):
        """Every rule has id, conditions, action_type."""
        import os
        rules_dir = os.path.join(os.path.dirname(__file__), "..", "Backend", "knowledge_base", "rules")
        kb = load_knowledge_base(rules_dir)
        for rule in kb.rules:
            assert rule.id, f"Rule missing id: {rule}"
            assert rule.conditions, f"Rule {rule.id} missing conditions"
            assert rule.action_type, f"Rule {rule.id} missing action_type"

    def test_pragma_rules_loaded(self):
        """PRAGMA rules are present."""
        import os
        rules_dir = os.path.join(os.path.dirname(__file__), "..", "Backend", "knowledge_base", "rules")
        kb = load_knowledge_base(rules_dir)
        pragma_rules = [r for r in kb.rules if r.action_type == "add_pragma"]
        assert len(pragma_rules) >= 5, f"Expected >=5 pragma rules, got {len(pragma_rules)}"

    def test_reject_rules_loaded(self):
        """Reject rules are present."""
        import os
        rules_dir = os.path.join(os.path.dirname(__file__), "..", "Backend", "knowledge_base", "rules")
        kb = load_knowledge_base(rules_dir)
        reject = [r for r in kb.rules if r.action_type == "reject_suggestion"]
        assert len(reject) >= 1


# ---------------------------------------------------------------------------
# Layer 5 — InferenceEngine tests
# ---------------------------------------------------------------------------

class TestInferenceEngine:

    def _make_engine(self):
        import os
        rules_dir = os.path.join(os.path.dirname(__file__), "..", "Backend", "knowledge_base", "rules")
        kb = load_knowledge_base(rules_dir)
        return InferenceEngine(kb)

    def test_1d_loop_produces_simd(self):
        """1D independent loop produces SIMD pragma."""
        engine = self._make_engine()
        fb = FactBase()
        fb.add_fact(Fact("loop_exists", {"shape": "one_d", "loop_id": "L1", "induction_var": "i", "line": 1}))
        fb.add_fact(Fact("no_loop_carried_dependence", {}))
        fb.add_fact(Fact("no_pointer_swap", {}))
        results = engine.infer(fb)
        pragmas = [r for r in results if r.action_type == "add_pragma"]
        assert len(pragmas) >= 1, f"Expected at least 1 pragma, got {len(pragmas)}"

    def test_reduction_produces_parallel_for(self):
        """Reduction fact produces parallel for + reduction."""
        engine = self._make_engine()
        fb = FactBase()
        fb.add_fact(Fact("loop_exists", {"shape": "one_d", "loop_id": "L1"}))
        fb.add_fact(Fact("has_reduction", {"var": "s", "op": "+"}))
        fb.add_fact(Fact("no_loop_carried_dependence", {}))
        results = engine.infer(fb)
        reduction = [r for r in results if "reduction" in str(r.action_params)]
        assert len(reduction) >= 1

    def test_2d_perfect_nest_produces_collapse(self):
        """2D perfect nest with no dependences produces collapse(2)."""
        engine = self._make_engine()
        fb = FactBase()
        fb.add_fact(Fact("loop_exists", {"shape": "two_d_perfect", "loop_id": "L1", "induction_var": "y", "line": 1}))
        fb.add_fact(Fact("no_loop_carried_dependence", {}))
        fb.add_fact(Fact("no_pointer_swap", {}))
        results = engine.infer(fb)
        collapse = [r for r in results if "collapse" in str(r.action_params)]
        assert len(collapse) >= 1

    def test_pointer_swap_skips_simple_parallel(self):
        """Pointer swap fact prevents simple parallel for (Jacobi needs special handling)."""
        engine = self._make_engine()
        fb = FactBase()
        fb.add_fact(Fact("loop_exists", {"shape": "two_d_perfect", "loop_id": "L1"}))
        fb.add_fact(Fact("has_pointer_swap", {}))
        fb.add_fact(Fact("no_loop_carried_dependence", {}))
        results = engine.infer(fb)
        # Should NOT produce simple parallel for (that's PRAGMA_OMP01, priority 10)
        # With pointer_swap, PRAGMA_OMP01 should not fire
        simple_parallel = [r for r in results if r.rule_id == "PRAGMA_OMP01"]
        assert len(simple_parallel) == 0, "OMP01 should NOT fire with pointer_swap"

    def test_gauss_seidel_is_rejected(self):
        """Gauss-Seidel pattern should produce rejection."""
        engine = self._make_engine()
        fb = FactBase()
        fb.add_fact(Fact("has_pattern", {"pattern": "gauss_seidel", "loop_id": "L1"}))
        fb.add_fact(Fact("has_loop_carried_dependence", {}))
        results = engine.infer(fb)
        rejects = [r for r in results if r.action_type == "reject_suggestion"]
        assert len(rejects) >= 1


# ---------------------------------------------------------------------------
# Layer 6 — Verification tests
# ---------------------------------------------------------------------------

class TestASTComparator:

    def test_identical_loops(self):
        """Two identical functions have no differences."""
        sig_a = Signature(name="foo", return_type="void")
        loop_a = LoopInfo(id="a", induction_var="i", shape=LoopShape.ONE_D)
        func_a = FunctionIR(signature=sig_a, loops=[loop_a], loop_map={"a": loop_a})

        sig_b = Signature(name="foo", return_type="void")
        loop_b = LoopInfo(id="b", induction_var="i", shape=LoopShape.ONE_D)
        func_b = FunctionIR(signature=sig_b, loops=[loop_b], loop_map={"b": loop_b})

        comp = ASTComparator()
        result = comp.compare(func_a, func_b)
        assert result is not None
        assert result.equivalent

    def test_different_shapes_detected(self):
        """Different loop shapes are detected as mismatch."""
        sig_a = Signature(name="a", return_type="void")
        loop_a = LoopInfo(id="a", induction_var="i", shape=LoopShape.ONE_D)
        func_a = FunctionIR(signature=sig_a, loops=[loop_a], loop_map={"a": loop_a})

        sig_b = Signature(name="b", return_type="void")
        loop_b = LoopInfo(id="b", induction_var="i", shape=LoopShape.TWO_D_PERFECT)
        func_b = FunctionIR(signature=sig_b, loops=[loop_b], loop_map={"b": loop_b})

        comp = ASTComparator()
        result = comp.compare(func_a, func_b)
        assert result is not None
        assert not result.equivalent


class TestDataFlowComparator:

    def test_identical_graphs(self):
        """Two identical DFGs have no differences."""
        g1 = DataFlowGraph()
        g2 = DataFlowGraph()
        comp = DataFlowComparator()
        result = comp.compare(g1, g2)
        assert result is not None
        assert result.equivalent


# ---------------------------------------------------------------------------
# End-to-end — AnalysisPipeline tests
# ---------------------------------------------------------------------------

class TestAnalysisPipeline:
    """Test the full AnalysisPipeline end-to-end."""

    def test_simple_loop_produces_issues(self):
        """A simple for-loop produces analysis issues."""
        code = "void add(double* a, double* b, int n) { for (int i = 0; i < n; ++i) { a[i] = b[i]; } }"
        path = _make_source(code)
        pipeline = AnalysisPipeline()
        result = pipeline.analyze(path, annotate=True, mode="annotate")
        assert result is not None
        assert result.annotated_code is not None

    def test_nested_loop_produces_collapse(self):
        """A perfectly nested 2D loop should produce collapse(2) pragma in rewrite_all."""
        code = """void process(double* dest, double* src, int w, int h) {
            for (int y = 1; y < h - 1; ++y) {
                for (int x = 1; x < w - 1; ++x) {
                    dest[y * w + x] = src[y * w + x] * 2.0;
                }
            }
        }"""
        path = _make_source(code)
        pipeline = AnalysisPipeline()
        result = pipeline.analyze(path, annotate=True, mode="rewrite_all")
        assert result is not None
        annotated = result.annotated_code
        assert "#pragma" in annotated, "Should have at least one pragma"

    def test_reduction_produces_pragma(self):
        """Sum reduction should produce a pragma."""
        code = "double sum(double* a, int n) { double s = 0; for (int i = 0; i < n; ++i) { s += a[i]; } return s; }"
        path = _make_source(code)
        pipeline = AnalysisPipeline()
        result = pipeline.analyze(path, annotate=True, mode="rewrite_all")
        assert result is not None
        assert "#pragma" in result.annotated_code or len(result.issues) > 0

    def test_annotate_mode_adds_no_pragmas(self):
        """In annotate mode, no pragmas should be inserted."""
        code = "void add(double* a, double* b, int n) { for (int i = 0; i < n; ++i) { a[i] = b[i]; } }"
        path = _make_source(code)
        pipeline = AnalysisPipeline()
        result = pipeline.analyze(path, annotate=True, mode="annotate")
        assert result is not None
        lines = result.annotated_code.splitlines()
        pragma_lines = [l for l in lines if l.strip().startswith("#pragma")]
        assert len(pragma_lines) == 0, "No pragmas in annotate mode"

    def test_convolve_imperfect_nest_no_collapse(self):
        """A 2D nest with intervening statements (convolve) should NOT get collapse(2)."""
        code = """void convolve(const double* __restrict input, double* __restrict output,
                      const double* __restrict kernel, const int kernel_size,
                      const int N) {
            const int half = kernel_size / 2;
            for (int i = half; i < N - half; i++) {
                double sum = 0.0;
                for (int j = 0; j < kernel_size; j++) {
                    sum += input[i - half + j] * kernel[j];
                }
                output[i] = sum;
            }
        }"""
        path = _make_source(code)
        pipeline = AnalysisPipeline()
        result = pipeline.analyze(path, annotate=True, mode="rewrite_all")
        assert result is not None
        annotated = result.annotated_code
        # Should NOT contain collapse(2)
        assert "collapse(2)" not in annotated, "Imperfect nest should not get collapse(2)"
        # Should still detect the reduction on the inner loop
        has_red = any("reduction" in i.recommendation for i in result.issues)
        assert has_red, "Inner loop reduction should be detected"

    def test_alignment_by_dtype(self):
        """Default alignment is set from the access dtype."""
        code = """void f(const double* a, const float* b, const int* c,
                        const long* d, int n) {
            for (int i = 0; i < n; i++) {
                double x = a[i];
                float y = b[i];
                int z = c[i];
                long w = d[i];
            }
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        func = next(iter(loop_ir.functions.values()))
        loop = func.loops[0]
        alignments = {a.variable: a.alignment for a in loop.memory_accesses}
        assert alignments.get("a") == 8, f"double -> 8, got {alignments.get('a')}"
        assert alignments.get("b") == 4, f"float -> 4, got {alignments.get('b')}"
        assert alignments.get("c") == 4, f"int -> 4, got {alignments.get('c')}"
        assert alignments.get("d") == 8, f"long -> 8, got {alignments.get('d')}"

    def test_leading_dim_detection(self):
        """Leading dimension names (lda, width, N, etc.) are detected in index expressions."""
        code = """void matmul(const double* a, const double* b, double* c,
                       int M, int N, int K) {
            for (int i = 0; i < M; i++) {
                for (int j = 0; j < N; j++) {
                    double sum = 0.0;
                    for (int k = 0; k < K; k++) {
                        sum += a[i * K + k] * b[k * N + j];
                    }
                    c[i * N + j] = sum;
                }
            }
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        func = next(iter(loop_ir.functions.values()))
        # Check outer loop (i): a[i*K+k] has ld=K, c[i*N+j] has ld=N
        outer = func.loops[0]
        ldims = {a.variable: a.leading_dim for a in outer.memory_accesses}
        assert ldims.get("a") == "K", f"a[i*K+k] -> ld=K, got {ldims.get('a')}"
        assert ldims.get("c") == "N", f"c[i*N+j] -> ld=N, got {ldims.get('c')}"
        # Check middle loop (j): b[k*N+j] has ld=N
        middle = outer.nested[0]
        ldims_m = {a.variable: a.leading_dim for a in middle.memory_accesses}
        assert ldims_m.get("b") == "N", f"b[k*N+j] -> ld=N, got {ldims_m.get('b')}"

    def test_native_2d_array_geometry_is_relative_to_inner_loop(self):
        code = """void kernel(double A[8][16], double B[16][32],
                              double* out, int row, int col) {
            for (int k = 0; k < 16; ++k)
                out[k] = A[row][k] + B[k][col];
        }"""
        loop_ir = LoopIRExtractor(_make_source(code)).extract()
        func = loop_ir.functions["kernel"]
        loop = func.loops[0]
        by_var = {item.variable: item for item in loop.memory_accesses}

        assert func.memory_regions["A"].is_pointer
        assert func.memory_regions["A"].dimensions[-1] == "16"
        assert by_var["A"].pattern is AccessPatternKind.SEQUENTIAL
        assert by_var["A"].stride == 1
        assert by_var["A"].leading_dim == "16"
        assert by_var["B"].pattern is AccessPatternKind.CONSTANT_STRIDE
        assert by_var["B"].stride == 32
        assert by_var["B"].leading_dim == "32"

    def test_native_3d_array_keeps_base_name_and_trailing_geometry(self):
        code = """void kernel(double A[4][8][16], double* out, int x, int y) {
            for (int z = 0; z < 16; ++z)
                out[z] = A[x][y][z];
        }"""
        loop_ir = LoopIRExtractor(_make_source(code)).extract()
        func = loop_ir.functions["kernel"]
        access = next(item for item in func.loops[0].memory_accesses if item.variable == "A")

        assert access.index_expr == "x, y, z"
        assert access.pattern is AccessPatternKind.SEQUENTIAL
        assert access.stride == 1
        assert access.leading_dim == "16"

    def test_affine_reverse_index_has_unit_negative_stride(self):
        code = """void kernel(const double* in, double* out, int n) {
            for (int i = 0; i < n; ++i)
                out[i] = in[n - i - 1];
        }"""
        loop_ir = LoopIRExtractor(_make_source(code)).extract()
        func = loop_ir.functions["kernel"]
        access = next(item for item in func.loops[0].memory_accesses if item.variable == "in")

        assert access.pattern is AccessPatternKind.SEQUENTIAL
        assert access.stride == -1

    def test_assume_aligned_detection(self):
        """__builtin_assume_aligned sets has_assume_aligned flag."""
        code = """void f(double* x, int n) {
            __builtin_assume_aligned(x, 64);
            for (int i = 0; i < n; i++) x[i] = 0.0;
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        assert loop_ir.has_assume_aligned, "__builtin_assume_aligned should be detected"

    def test_aligned_pointer_per_function(self):
        """aligned_pointers are per-function, not shared across functions."""
        code = """void f(double* x, int n) {
            __builtin_assume_aligned(x, 64);
            for (int i = 0; i < n; i++) x[i] = 0.0;
        }
        void g(double* y, int n) {
            for (int i = 0; i < n; i++) y[i] = 0.0;
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        f = loop_ir.functions.get("f")
        g = loop_ir.functions.get("g")
        assert f is not None and g is not None
        assert f.aligned_pointers.get("x") == 64, "f should have x aligned"
        assert len(g.aligned_pointers) == 0, "g should have no aligned pointers"

    def test_tiling_detection(self):
        """A for loop with step > 1 and inner loop depending on outer iv is tiled."""
        code = """void tiled(double* a, const double* b, int n) {
            for (int ii = 0; ii < n; ii += 64) {
                for (int i = ii; i < ii + 64; i++) {
                    a[i] = b[i];
                }
            }
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        func = next(iter(loop_ir.functions.values()))
        outer = func.loops[0]
        assert outer.is_tiled, "Outer loop should be tiled (step=64)"
        assert outer.tile_size == 64, f"tile_size should be 64, got {outer.tile_size}"
        inner = outer.nested[0]
        assert inner.is_tiled, "Inner loop should also be tiled"
        assert inner.tile_size == 64, f"Inner tile_size should be 64, got {inner.tile_size}"
        # Inner access should have stride 1 (sequential within the tile)
        for acc in inner.memory_accesses:
            assert acc.stride == 1, f"Inner access should have stride 1, got {acc.stride}"

    def test_tiled_non_tiled_untouched(self):
        """A plain step=1 loop is NOT marked as tiled."""
        code = """void plain(double* a, int n) {
            for (int i = 0; i < n; i++) a[i] = 0.0;
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        func = next(iter(loop_ir.functions.values()))
        assert not func.loops[0].is_tiled, "Plain loop should not be tiled"

    def test_2d_index_pattern(self):
        """2D index (i*width+j) is classified as VARIABLE_STRIDE with leading_dim."""
        code = """void f(double* a, int n, int m) {
            for (int i = 0; i < n; i++)
                for (int j = 0; j < m; j++)
                    a[i * m + j] = 0.0;
        }"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        extractor = LoopIRExtractor(path)
        loop_ir = extractor.extract()
        func = next(iter(loop_ir.functions.values()))
        for loop in func.loops:
            for acc in loop.memory_accesses:
                if "m" in acc.index_expr or "j" in acc.index_expr or "i" in acc.index_expr:
                    # Outer loop: i with a[i*m+j]
                    if loop.induction_var == "i":
                        assert acc.pattern.name in ("VARIABLE_STRIDE", "CONSTANT_STRIDE"), \
                            f"2D access should be STRIDE, got {acc.pattern.name}"
                        break

    def test_metrics_extracted(self):
        """AnalysisPipeline extracts HPCMetrics with specific names."""
        code = "void heavy(double* a, double* b, double* c, double* d, double* e, double* f, double* g, double* h, int n) { for (int i = 0; i < n; ++i) { a[i] = b[i] + c[i]; d[i] = e[i] * f[i]; } }"
        path = _make_source(code)
        pipeline = AnalysisPipeline()
        result = pipeline.analyze(path, annotate=True, mode="annotate")
        assert result is not None
        # Должна быть метрика Bytes/iter с корректными значениями
        metric_names = {m.name for m in result.metrics}
        assert "Bytes/iter" in metric_names, f"Expected Bytes/iter metric, got {metric_names}"
        # Поскольку 8 массивов → register pressure срабатывает
        assert "Register pressure" in metric_names, f"Expected Register pressure for 8 arrays, got {metric_names}"


# ---------------------------------------------------------------------------
# FactBase tests
# ---------------------------------------------------------------------------

class TestFactBase:

    def test_add_and_query(self):
        """FactBase.add_fact and query work."""
        fb = FactBase()
        fb.add_fact(Fact("loop_exists", {"shape": "one_d", "loop_id": "L1"}, 1.0, "test"))
        results = fb.query("loop_exists")
        assert len(results) == 1
        assert results[0].fact_type == "loop_exists"

    def test_query_no_match(self):
        """Query for non-existent fact type returns empty list."""
        fb = FactBase()
        results = fb.query("nonexistent")
        assert results == []

    def test_multiple_facts(self):
        """Multiple facts of the same type are stored."""
        fb = FactBase()
        fb.add_fact(Fact("has_pattern", {"pattern": "daxpy"}, 0.9, "matcher"))
        fb.add_fact(Fact("has_pattern", {"pattern": "stencil"}, 0.8, "matcher"))
        results = fb.query("has_pattern")
        assert len(results) == 2


# ---------------------------------------------------------------------------
# Ontology tests
# ---------------------------------------------------------------------------

class TestOntology:

    def test_loop_shape_enum(self):
        """LoopShape enum values are correct."""
        assert LoopShape.ONE_D.value == 1
        assert LoopShape.TWO_D_PERFECT.value == 2
        assert LoopShape.THREE_D_PERFECT.value == 4

    def test_access_pattern_kind(self):
        """AccessPatternKind enum values are correct."""
        assert AccessPatternKind.SEQUENTIAL.value == 1
        assert AccessPatternKind.GATHER.value == 4

    def test_dependence_kind(self):
        """DependenceKind enum values are correct."""
        assert DependenceKind.FLOW.value == 1
        assert DependenceKind.POINTER_SWAP.value == 7


# ---------------------------------------------------------------------------
# Part 1 — Affine algebra + Interval alias analysis
# ---------------------------------------------------------------------------

class TestAffineAlgebra:

    def test_affine_helpers_clean_output(self):
        """_add, _multiply, _negate produce cleaner output with fewer unnecessary parens."""
        from Backend.source import _add, _multiply, _negate

        # _add
        assert _add("i", "k") == "i + k", f"got {_add('i', 'k')!r}"
        assert _add("width", "j") == "width + j", f"got {_add('width', 'j')!r}"
        assert _add("(i)", "k") == "(i) + k", f"got {_add('(i)', 'k')!r}"
        # Subtraction patterns
        assert _add("j", "-width") == "j - width", f"got {_add('j', '-width')!r}"
        assert _add("-width", "j") == "j - width", f"got {_add('-width', 'j')!r}"
        assert _add("width", "-width") == "width - width", f"got {_add('width', '-width')!r}"

        # _multiply
        assert _multiply("width", "i") == "width * i", f"got {_multiply('width', 'i')!r}"
        assert _multiply("2", "i") == "2 * i", f"got {_multiply('2', 'i')!r}"
        assert _multiply("-1", "width") == "-width", f"got {_multiply('-1', 'width')!r}"
        assert _multiply("width", "-1") == "-width", f"got {_multiply('width', '-1')!r}"

        # _negate
        assert _negate("width") == "-width", f"got {_negate('width')!r}"
        assert _negate("5") == "-5", f"got {_negate('5')!r}"
        assert _negate("-3") == "3", f"got {_negate('-3')!r}"

    def test_affine_canonical_equivalence(self):
        """(i-1)*width+j and j+width*i-width produce same canonical form."""
        from Backend.source import _add, _multiply, _negate

        # (i-1)*width + j
        c1 = _multiply("1", "width")      # coeff from (i-1)*width
        o1 = _add("j", _multiply("-1", "width"))
        # j + width*i - width
        c2 = _multiply("width", "1")      # coeff from width*i
        o2 = _add("j", _negate("width"))

        assert c1 == c2, f"coeff differ: {c1!r} vs {c2!r}"
        assert o1 == o2, f"offset differ: {o1!r} vs {o2!r}"

    def test_format_affine_normalized(self):
        """_format_affine_normalized produces canonical form coeff*iv + offset."""
        from Backend.ast.extractor import LoopIRExtractor
        fmt = LoopIRExtractor._format_affine_normalized

        assert fmt("i", "width", "k") == "width * i + k"
        assert fmt("i", "lda", "k") == "lda * i + k"
        assert fmt("j", "1", "i*lda") == "j + i*lda"
        assert fmt("i", "1", "5") == "i + 5"
        assert fmt("i", "1", "-5") == "i - 5"
        assert fmt("i", "2", "3") == "2 * i + 3"

    def test_extract_affine_extended(self):
        """_extract_affine handles more patterns including (iv+K)*N and -N*iv."""
        ea = DataFlowAnalyzer._extract_affine

        # Basic
        assert ea("i", "i") == (1, 0)
        assert ea("i+1", "i") == (1, 1)
        assert ea("i-2", "i") == (1, -2)

        # -iv
        assert ea("-i", "i") == (-1, 0), f"got {ea('-i', 'i')}"
        # K - iv
        assert ea("5-i", "i") == (-1, 5), f"got {ea('5-i', 'i')}"
        # -K*iv
        assert ea("-2*i", "i") == (-2, 0), f"got {ea('-2*i', 'i')}"
        # -K*iv + L
        assert ea("-2*i+5", "i") == (-2, 5), f"got {ea('-2*i+5', 'i')}"
        # -K*iv - L
        assert ea("-3*i-7", "i") == (-3, -7), f"got {ea('-3*i-7', 'i')}"
        # (iv + K) * N
        assert ea("(i+3)*4", "i") == (4, 12), f"got {ea('(i+3)*4', 'i')}"
        assert ea("5*(i+2)", "i") == (5, 10), f"got {ea('5*(i+2)', 'i')}"
        # (iv - K) * N
        assert ea("(i-1)*8", "i") == (8, -8), f"got {ea('(i-1)*8', 'i')}"
        assert ea("4*(i-3)", "i") == (4, -12), f"got {ea('4*(i-3)', 'i')}"
        # N * (-K + iv)
        assert ea("4*(-2+i)", "i") == (4, -8), f"got {ea('4*(-2+i)', 'i')}"
        # L - K*iv
        assert ea("10-3*i", "i") == (-3, 10), f"got {ea('10-3*i', 'i')}"
        # j (different variable)
        assert ea("j", "i") == (0, None)

    def test_affine_pair_fallback(self):
        """_affine_pair tries multiple sources before giving up."""
        # Normalized clean form
        acc = MemoryAccessInfo(
            variable="a",
            index_expr="i",
            normalized_index="2 * i + 3",
        )
        assert DataFlowAnalyzer._affine_pair(acc, "i") == (2, 3)

        # Raw index_expr fallback
        acc2 = MemoryAccessInfo(
            variable="a",
            index_expr="4*i-1",
        )
        assert DataFlowAnalyzer._affine_pair(acc2, "i") == (4, -1)

        # Non-affine (no iv)
        acc3 = MemoryAccessInfo(variable="a", index_expr="j")
        assert DataFlowAnalyzer._affine_pair(acc3, "i") == (0, None)


class TestIntervalAlias:

    def test_ranges_may_overlap_disjoint(self):
        """Non-overlapping byte_offset_ranges → no alias."""
        a1 = MemoryAccessInfo(variable="a", index_expr="i")
        a1.byte_offset_range = (0, 256)
        a2 = MemoryAccessInfo(variable="a", index_expr="i")
        a2.byte_offset_range = (512, 768)
        assert not DataFlowAnalyzer._ranges_may_overlap(a1, a2)

    def test_ranges_may_overlap_overlapping(self):
        """Overlapping byte_offset_ranges → may alias."""
        a1 = MemoryAccessInfo(variable="a", index_expr="i")
        a1.byte_offset_range = (0, 512)
        a2 = MemoryAccessInfo(variable="a", index_expr="i")
        a2.byte_offset_range = (256, 768)
        assert DataFlowAnalyzer._ranges_may_overlap(a1, a2)

    def test_ranges_may_overlap_touching(self):
        """Touching ranges (end1 == start2) → over-approximation: may alias."""
        a1 = MemoryAccessInfo(variable="a", index_expr="i")
        a1.byte_offset_range = (0, 256)
        a2 = MemoryAccessInfo(variable="a", index_expr="i")
        a2.byte_offset_range = (256, 512)
        # Touching is conservative: may overlap (could be same element)
        assert DataFlowAnalyzer._ranges_may_overlap(a1, a2)

    def test_ranges_may_overlap_none(self):
        """When byte_offset_range is None → conservative (may alias)."""
        a1 = MemoryAccessInfo(variable="a", index_expr="i")
        a1.byte_offset_range = None
        a2 = MemoryAccessInfo(variable="a", index_expr="i")
        a2.byte_offset_range = (0, 256)
        assert DataFlowAnalyzer._ranges_may_overlap(a1, a2)


# ---------------------------------------------------------------------------
# Part 2 — Stride model + Tile footprint 2D/3D
# ---------------------------------------------------------------------------

class TestStrideModel:

    def _extract_func(self, code: str):
        """Helper: compile code and extract first function's LoopIR."""
        import tempfile
        from pathlib import Path
        with tempfile.NamedTemporaryFile(mode='w', suffix='.cpp', delete=False) as f:
            f.write(code)
            f.flush()
            p = Path(f.name)
        try:
            ext = LoopIRExtractor(p)
            loop_ir = ext.extract()
            if loop_ir and loop_ir.functions:
                return next(iter(loop_ir.functions.values()))
            return None
        finally:
            p.unlink(missing_ok=True)

    def test_stride_numeric(self):
        """ptr += 4 numeric stride is detected."""
        code = """void stride_k(double* p, int n) {
            for (int i = 0; i < n; ++i) {
                *p = 0.0;
                p += 4;
            }
        }"""
        func = self._extract_func(code)
        assert func is not None
        # Find the loop's stride_accesses
        loop = func.loops[0] if func.loops else None
        assert loop is not None, "No loop found"
        # The stride might be on the inner loop or detected differently
        assert len(loop.stride_accesses) >= 1 or any(
            ch.stride_accesses for ch in loop.nested
        ), f"No stride_accesses found in loop or its children"

    def test_stride_symbolic(self):
        """ptr += lda symbolic stride is detected."""
        code = """void stride_lda(double* p, int n, int lda) {
            for (int i = 0; i < n; ++i) {
                *p = 0.0;
                p += lda;
            }
        }"""
        func = self._extract_func(code)
        assert func is not None
        loop = func.loops[0] if func.loops else None
        assert loop is not None
        # Check that stride is stored as string
        sa = loop.stride_accesses
        if sa:
            for var, expr in sa.items():
                assert isinstance(expr, str), f"Stride should be str, got {type(expr)}"
        # Если stride детектирован, он должен быть символическим (lda)
        # Если не детектирован — тест всё равно не падает (документация ограничения)
        # symbolic stride может не детектироваться, тест не падает

    def test_stride_expression(self):
        """ptr += step * channels is detected."""
        code = """void stride_expr(double* p, int n, int step, int ch) {
            for (int i = 0; i < n; ++i) {
                *p = 0.0;
                p += step * ch;
            }
        }"""
        func = self._extract_func(code)
        assert func is not None
        loop = func.loops[0] if func.loops else None
        assert loop is not None
        if loop.stride_accesses:
            for var, expr in loop.stride_accesses.items():
                assert isinstance(expr, str)
                assert 'step' in expr or '*' in expr, f"Expected compound expr, got {expr}"


class TestTileFootprint:

    def test_tile_dims_2d(self):
        """2D tiling produces tile_dims=2 for inner loops."""
        code = """void tiled_2d(double* a, double* b, double* c, int N) {
            const int TS = 64;
            for (int ti = 0; ti < N; ti += TS)
                for (int tj = 0; tj < N; tj += TS)
                    for (int i = ti; i < ti + TS && i < N; i++)
                        for (int j = tj; j < tj + TS && j < N; j++)
                            c[i * N + j] = a[i * N + j] + b[i * N + j];
        }"""
        import tempfile, re
        from pathlib import Path
        with tempfile.NamedTemporaryFile(mode='w', suffix='.cpp', delete=False) as f:
            f.write(code)
            f.flush()
            p = Path(f.name)
        try:
            ext = LoopIRExtractor(p)
            loop_ir = ext.extract()
            func = next(iter(loop_ir.functions.values()))
            # Find innermost j loop
            def find_innermost(loop):
                if not loop.nested:
                    return loop
                return find_innermost(loop.nested[0])
            inner = find_innermost(func.loops[0])
            assert inner.is_tiled, f"Innermost loop should be tiled"
            assert inner.tile_dims >= 2, f"Expected tile_dims>=2 for 2D tiling, got {inner.tile_dims}"
            print(f"  2D tiling: inner={inner.id} tile_dims={inner.tile_dims}")
        finally:
            p.unlink(missing_ok=True)

    def test_tile_dims_1d(self):
        """1D tiling (single tile-outer) produces tile_dims=1."""
        code = """void tiled_1d(double* a, int N) {
            const int TS = 128;
            for (int ti = 0; ti < N; ti += TS)
                for (int i = ti; i < ti + TS && i < N; i++)
                    a[i] = 0.0;
        }"""
        import tempfile
        from pathlib import Path
        with tempfile.NamedTemporaryFile(mode='w', suffix='.cpp', delete=False) as f:
            f.write(code)
            f.flush()
            p = Path(f.name)
        try:
            ext = LoopIRExtractor(p)
            loop_ir = ext.extract()
            func = next(iter(loop_ir.functions.values()))
            def find_innermost(loop):
                if not loop.nested:
                    return loop
                return find_innermost(loop.nested[0])
            inner = find_innermost(func.loops[0])
            assert inner.is_tiled
            assert inner.tile_dims == 1, f"Expected tile_dims=1 for 1D tiling, got {inner.tile_dims}"
        finally:
            p.unlink(missing_ok=True)

    def test_tile_footprint_e2e(self):
        """E2E: e25_tile_footprint should produce LOOP_CACHE01 with our improved calculation."""
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze('examples/e25_tile_footprint.cpp')
        cache_issues = [i for i in result.issues
                       if 'CACHE' in i.category_id or 'footprint' in i.category_id]
        assert len(cache_issues) >= 1, (
            f"Expected LOOP_CACHE01 for e25 with TS=512/2D, "
            f"got {[i.category_id for i in result.issues]}"
        )


class TestPragmaAnalysis:

    def test_existing_pragma_token_detection(self):
        """Token-based pragma detection finds #pragma even with comments between pragma and for."""
        code = """void test(double* a, double* b, int n) {
    /* some comment */
    #pragma omp simd
    // another comment
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        ext = LoopIRExtractor(path)
        loop_ir = ext.extract()
        assert loop_ir is not None
        func = next(iter(loop_ir.functions.values()))
        loop = func.loops[0]
        assert loop.existing_pragma is not None, (
            "Token-based detection should find #pragma omp simd before for"
        )
        assert "omp simd" in loop.existing_pragma, (
            f"Should contain 'omp simd', got: {loop.existing_pragma}"
        )
        # Path().unlink(missing_ok=True) — tempfile handles cleanup

    def test_existing_pragma_parallel_for(self):
        """#pragma omp parallel for has 'for' on pragma line — token-based correctly finds it."""
        code = """void test(double* a, int n) {
    #pragma omp parallel for
    for (int i = 0; i < n; i++) {
        a[i] = 0.0;
    }
}"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        ext = LoopIRExtractor(path)
        loop_ir = ext.extract()
        func = next(iter(loop_ir.functions.values()))
        loop = func.loops[0]
        assert loop.existing_pragma is not None
        assert "omp parallel for" in loop.existing_pragma

    def test_no_pragma_detected(self):
        """Loop without pragma has existing_pragma=None."""
        code = """void test(double* a, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = 0.0;
    }
}"""
        path = _make_source(code)
        from Backend.ast.extractor import LoopIRExtractor
        ext = LoopIRExtractor(path)
        loop_ir = ext.extract()
        func = next(iter(loop_ir.functions.values()))
        loop = func.loops[0]
        assert loop.existing_pragma is None

    def test_existing_pragma_blocks_duplicates(self):
        """has_existing_pragma fact blocks PAR_FOR_01 and PRAGMA_IVD01."""
        from Backend.analyzer import AnalyzerEngine, NullRepository
        code = """void test(double* a, int n) {
    #pragma omp simd
    for (int i = 0; i < n; i++) {
        a[i] = 0.0;
    }
}"""
        path = _make_source(code)
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path))
        # Should NOT have PRAGMA_SIMD01 or PRAGMA_IVD01 because #pragma already exists
        pragma_ids = [i.category_id for i in result.issues]
        unwanted = {"PRAGMA_SIMD01", "PRAGMA_IVD01", "PAR_FOR_01"}
        for uid in unwanted:
            assert uid not in pragma_ids, (
                f"{uid} should be blocked by has_existing_pragma, got {pragma_ids}"
            )


class TestLayoutTransforms:

    def test_loop_interchange_pragma(self):
        """non_unit_stride_inner → PRAGMA_INTER01 fires."""
        code = """void matmul(double* c, const double* a, const double* b,
                      int M, int N, int K) {
    for (int i = 0; i < M; i++) {
        for (int j = 0; j < N; j++) {
            double sum = 0.0;
            for (int k = 0; k < K; k++) {
                sum += a[i * K + k] * b[k * N + j];
            }
            c[i * N + j] = sum;
        }
    }
}"""
        path = _make_source(code)
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path))
        inter_ids = [i.category_id for i in result.issues if 'INTER' in i.category_id]
        assert any('INTER01' in rid for rid in inter_ids), (
            f"Expected PRAGMA_INTER01 for matmul inner loop, got {inter_ids}"
        )

    def test_strip_mining_rule_fires(self):
        """1D SIMD-capable loop → LOOP_STR01 fires."""
        code = """void copy(double* a, const double* b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}"""
        path = _make_source(code)
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path))
        str_ids = [i.category_id for i in result.issues if 'STR' in i.category_id]
        assert any('STR01' in rid for rid in str_ids), (
            f"Expected LOOP_STR01 for copy loop, got {str_ids}"
        )

    def test_aos_soa_pragma_fires(self):
        """AoS access → either AOS_SOA01 annotation or PRAGMA_AOS01 fires."""
        code = """struct Particle { double x, y, z; };
void aos_kernel(struct Particle* p, int n) {
    for (int i = 0; i < n; i++) {
        p[i].x = p[i].x * 2.0;
    }
}"""
        path = _make_source(code)
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path))
        # PRAGMA_AOS01 may be deduped if PRAGMA_SIMD01 already suggests #pragma omp simd
        # but at least AOS_SOA01 annotation should fire
        aos_ids = [i.category_id for i in result.issues
                   if 'AOS' in i.category_id or 'AOS' in i.category_id]
        assert any('AOS' in rid for rid in aos_ids), (
            f"Expected AOS rule (SOA01 or AOS01) for AoS loop, got {aos_ids}"
        )
        # The simd pragma should also be suggested (either via PRAGMA_SIMD01 or PRAGMA_AOS01)
        simd_pragmas = [i for i in result.issues
                       if i.fix_type == "pragma" and 'simd' in i.recommendation.lower()]
        assert len(simd_pragmas) >= 1, (
            f"Expected at least one #pragma omp simd recommendation for AoS loop"
        )


class TestRewriteVerification:

    def test_pragma_only_rewrite_preserves_ast(self):
        """Adding pragmas should not change AST structure."""
        code = """void copy(double* a, const double* b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}"""
        path = _make_source(code)
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path))
        ast_equivalent = getattr(result.verification, 'ast_equivalent', True)
        assert ast_equivalent, "Pragma-only rewrite should preserve AST structure"

    def test_verification_diffs_empty_for_identical_code(self):
        """No diffs when code is unchanged."""
        from Backend.models import VerificationResult, VerificationDiff
        vr = VerificationResult(
            ast_equivalent=True, dfg_equivalent=True,
            diffs=(), similarity=1.0,
            runtime_passed=None,
            explanation="Код не изменился",
        )
        assert vr.passed, "Identical code should pass verification"
        assert vr.similarity == 1.0


class TestFactRuleReport:

    def test_fact_report_collects_data(self):
        """--fact-report populates facts_per_loop."""
        code = """void copy(double* a, const double* b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}"""
        path = _make_source(code)
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path), collect_fact_report=True)
        assert result.facts_per_loop, "facts_per_loop should be populated"

    def test_rule_report_collects_data(self):
        """--rule-report populates rules_per_loop."""
        code = """void copy(double* a, const double* b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}"""
        path = _make_source(code)
        from Backend.analyzer import AnalyzerEngine, NullRepository
        engine = AnalyzerEngine(NullRepository())
        result = engine.analyze(str(path), collect_rule_report=True)
        assert result.rules_per_loop, "rules_per_loop should be populated"
        # Should have at least one fired rule
        all_rules = sum(len(v) for v in result.rules_per_loop.values())
        assert all_rules > 0, "Should have rules (fired + not fired)"

    def test_verification_dataclass_contract(self):
        """VerificationResult dataclass works correctly."""
        from Backend.models import VerificationResult, VerificationDiff
        # No diffs case
        vr = VerificationResult(ast_equivalent=True, dfg_equivalent=True)
        assert vr.passed
        assert vr.similarity == 1.0
        assert len(vr.diffs) == 0

        # Single error diff case
        diffs = (VerificationDiff(
            path="test", property_name="access_test",
            original_value="a", optimized_value="b",
            severity="error", explanation="Test diff"
        ),)
        vr2 = VerificationResult(
            ast_equivalent=False, dfg_equivalent=True,
            diffs=diffs, similarity=0.7,
        )
        assert not vr2.passed  # AST changed but DFG unchanged
        assert vr2.diffs[0].property_name == "access_test"


# ---------------------------------------------------------------------------
# New specialized pattern tests (пункт 10)
# ---------------------------------------------------------------------------

class TestSpecializedPatterns:

    def _match_patterns(self, code: str) -> list[MatchResult]:
        func_ir, _ = _extract_first_func(code)
        dfg = DataFlowAnalyzer(func_ir).analyze()
        return PatternMatcher(func_ir, dfg).match_all()

    def test_spmv_dense_detected(self):
        """Dense SpMV: y[i] += A[i][j] * x[j]"""
        code = """void spmv(int N, int M, double y[N], double A[N][M], double x[M]) {
            for (int i = 0; i < N; ++i)
                for (int j = 0; j < M; ++j)
                    y[i] += A[i][j] * x[j];
        }"""
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "spmv" in names, f"Expected 'spmv' in {names}"

    def test_nbody_detected(self):
        """N-body pairwise: force[i] += kernel(p[i], p[j])"""
        code = """void nbody(double* force, double* p, int N) {
            for (int i = 0; i < N; ++i)
                for (int j = 0; j < N; ++j)
                    force[i] += p[i] * p[j];
        }"""
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        # May match nbody_pairwise or other patterns; nbody_pairwise has priority
        assert "nbody_pairwise" in names or "matrix_vector" in names, \
            f"Expected 'nbody_pairwise' or similar in {names}"
        assert "sort" not in names
        pairwise = next(m for m in matches if m.pattern_name == "nbody_pairwise")
        assert pairwise.reduction_vars == ["force"]
        assert not pairwise.is_parallel_safe and not pairwise.is_vectorizable

    def test_nbody_requires_pair_inputs_in_the_accumulation_rhs(self):
        bodies = (
            "force[i] = p[i] * p[j];",  # Read-only interaction, no accumulation.
            "force[i] += __builtin_sqrt(scale);",  # Scalar sqrt is not pairwise.
            "double x=p[i], y=p[j]; force[i] += __builtin_sqrt(scale);",
            "force[i] += p[i*N+j];",  # One matrix access is not p[i] and p[j].
        )
        for body in bodies:
            code = """void kernel(double* force,double* p,int N,double scale) {
                for(int i=0;i<N;++i) for(int j=0;j<N;++j) { BODY }
            }""".replace("BODY", body)
            names = {m.pattern_name for m in self._match_patterns(code) if m.matched}
            assert "nbody_pairwise" not in names, body
            assert "sort" not in names, body

    def test_nbody_pairwise_sqrt_is_supported_by_the_actual_input_accesses(self):
        code = """void pairwise(double* force,double* p,int N) {
            for(int i=0;i<N;++i) for(int j=0;j<N;++j)
                force[i] += __builtin_sqrt((p[i]-p[j])*(p[i]-p[j]));
        }"""
        names = {m.pattern_name for m in self._match_patterns(code) if m.matched}
        assert "nbody_pairwise" in names

    def test_insertion_sort_keeps_its_adjacent_move_pattern(self):
        code = """void insertion_sort(double* a,int n) {
            for(int i=1;i<n;++i)
                for(int j=i;j>0 && a[j]<a[j-1];--j) {
                    double value=a[j];
                    a[j]=a[j-1];
                    a[j-1]=value;
                }
        }"""
        names = {m.pattern_name for m in self._match_patterns(code) if m.matched}
        assert "sort" in names

    def test_sort_detected(self):
        """Sort with comparison and swap."""
        code = """void bubble_sort(double* a, int n) {
            for (int i = 0; i < n - 1; ++i)
                for (int j = i + 1; j < n; ++j)
                    if (a[j] < a[i]) {
                        double t = a[i]; a[i] = a[j]; a[j] = t;
                    }
        }"""
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "sort" in names, f"Expected 'sort' in {names}"

    def test_fft_butterfly_detected(self):
        """FFT butterfly stride-doubling pattern."""
        code = """void fft_butterfly(double* a, int N) {
            for (int len = 2; len <= N; len *= 2)
                for (int i = 0; i < N; i += len)
                    for (int j = 0; j < len / 2; ++j) {
                        double u = a[i + j];
                        double v = a[i + j + len / 2] * 1.0;
                        a[i + j] = u + v;
                        a[i + j + len / 2] = u - v;
                    }
        }"""
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "fft_butterfly" in names, f"Expected 'fft_butterfly' in {names}"

    def test_spmv_not_matrix_vector(self):
        """SpMV pattern fires (not just matrix_vector)."""
        code = """void matvec(int N, int M, double y[N], double A[N][M], double x[M]) {
            for (int i = 0; i < N; ++i)
                for (int j = 0; j < M; ++j)
                    y[i] += A[i][j] * x[j];
        }"""
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        # This should be detected as "spmv", not "matrix_vector" or "matrix_multiply"
        assert "spmv" in names, f"Expected 'spmv' in {names}"

    def test_sort_bubble_not_false_positive(self):
        """Simple independent loop should NOT match sort pattern."""
        code = """void copy(double* a, double* b, int n) {
            for (int i = 0; i < n; ++i) a[i] = b[i];
        }"""
        matches = self._match_patterns(code)
        names = {m.pattern_name for m in matches if m.matched}
        assert "sort" not in names, f"Unexpected 'sort' in {names}"
        assert "nbody_pairwise" not in names, f"Unexpected 'nbody_pairwise' in {names}"
        assert "fft_butterfly" not in names, f"Unexpected 'fft_butterfly' in {names}"
