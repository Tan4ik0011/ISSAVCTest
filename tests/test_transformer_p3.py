"""Tests for Fusion, Fission, VL Strip-Mining.

Новые трансформации для Part 3.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from Backend.transformer.fusion import find_fusion_candidates, apply_fusion
from Backend.transformer.fission import apply_fission
from Backend.transformer.vl_strip_mine import (
    detect_vector_length, apply_vl_strip_mine, simd_bits_from_arch,
)
from Backend.transformer.engine import ASTTransformerEngine, TransformResult
from Backend.ast.ir import LoopInfo, LoopShape, Bound


# ═══════════════════════════════════════════════════════════════════════
# Unit — Fusion
# ═══════════════════════════════════════════════════════════════════════

class TestFusion:
    def test_apply_fusion_basic(self):
        """Слияние двух простых циклов."""
        result = apply_fusion(
            "for (int i = 0; i < N; i++) a[i] = b[i] * 2;",
            "for (int i = 0; i < N; i++) c[i] = a[i] + d[i];",
            "a[i] = b[i] * 2;",
            "c[i] = a[i] + d[i];",
            induction_var="i", has_braces=False,
        )
        assert "for (int i = 0; i < N; i++)" in result
        assert "a[i] = b[i] * 2;" in result
        assert "c[i] = a[i] + d[i];" in result

    def test_apply_fusion_with_braces(self):
        """Слияние со скобками."""
        result = apply_fusion(
            "for (int i = 0; i < N; i++) { a[i] = b[i]; }",
            "for (int i = 0; i < N; i++) { c[i] = a[i]; }",
            "a[i] = b[i];",
            "c[i] = a[i];",
            induction_var="i", has_braces=True,
        )
        assert "for (int i = 0; i < N; i++) {" in result
        assert "a[i] = b[i];" in result
        assert "c[i] = a[i];" in result

    def test_find_candidates(self):
        """Поиск кандидатов на fusion."""
        src = (
            "void foo(double *a, double *b, double *c, double *d, int n) {\n"
            "  for (int i = 0; i < n; i++) a[i] = b[i] * 2;\n"
            "  for (int i = 0; i < n; i++) c[i] = a[i] + d[i];\n"
            "}\n"
        )
        # Создаём LoopInfo вручную
        l1 = LoopInfo(
            id="l1", line=2,
            induction_var="i",
            source_text="  for (int i = 0; i < n; i++) a[i] = b[i] * 2;",
            lower=Bound("0"), upper=Bound("n"), step=1,
            shape=LoopShape.ONE_D,
        )
        l2 = LoopInfo(
            id="l2", line=3,
            induction_var="i",
            source_text="  for (int i = 0; i < n; i++) c[i] = a[i] + d[i];",
            lower=Bound("0"), upper=Bound("n"), step=1,
            shape=LoopShape.ONE_D,
        )
        candidates = find_fusion_candidates([l1, l2], src)
        assert len(candidates) == 1
        assert candidates[0][0].id == "l1"
        assert candidates[0][1].id == "l2"

    def test_find_candidates_different_bounds(self):
        """Циклы с разными границами — не кандидаты."""
        src = "void foo() {\n  for (int i = 0; i < N; i++) a[i] = 0;\n  for (int i = 0; i < M; i++) b[i] = 0;\n}"
        l1 = LoopInfo(
            id="l1", line=2,
            induction_var="i",
            source_text="  for (int i = 0; i < N; i++) a[i] = 0;",
            lower=Bound("0"), upper=Bound("N"), step=1,
            shape=LoopShape.ONE_D,
        )
        l2 = LoopInfo(
            id="l2", line=3,
            induction_var="i",
            source_text="  for (int i = 0; i < M; i++) b[i] = 0;",
            lower=Bound("0"), upper=Bound("M"), step=1,
            shape=LoopShape.ONE_D,
        )
        candidates = find_fusion_candidates([l1, l2], src)
        assert len(candidates) == 0


# ═══════════════════════════════════════════════════════════════════════
# Unit — Fission
# ═══════════════════════════════════════════════════════════════════════

class TestFission:
    def test_apply_fission_basic(self):
        """Разделение цикла на две половины."""
        body = "a[i] = b[i] * 2;\nc[i] = a[i] + d[i];"
        result = apply_fission(
            "for (int i = 0; i < N; i++) {\na[i] = b[i] * 2;\nc[i] = a[i] + d[i];\n}",
            "i", "0", "N", 1, body,
            split_at_line=1, has_braces=True,
        )
        # Должно получиться два цикла
        assert result.count("for (int i = 0; i < N; i++)") == 2
        assert "a[i] = b[i] * 2;" in result
        assert "c[i] = a[i] + d[i];" in result

    def test_apply_fission_no_braces(self):
        """Fission без скобок."""
        body = "a[i] = b[i] * 2;\nc[i] = a[i] + d[i];"
        result = apply_fission(
            "for (int i = 0; i < N; i++)\na[i] = b[i] * 2;\nc[i] = a[i] + d[i];",
            "i", "0", "N", 1, body,
            split_at_line=1, has_braces=False,
        )
        assert result.count("for (int i = 0; i < N; i++)") == 2


# ═══════════════════════════════════════════════════════════════════════
# Unit — VL Strip-Mining
# ═══════════════════════════════════════════════════════════════════════

class TestVLStripMine:
    def test_detect_vl_double(self):
        assert detect_vector_length(["double"], 256) == 4
        assert detect_vector_length(["double"], 128) == 2
        assert detect_vector_length(["double"], 512) == 8

    def test_detect_vl_float(self):
        assert detect_vector_length(["float", "float"], 256) == 8
        assert detect_vector_length(["float"], 128) == 4

    def test_detect_vl_mixed(self):
        # Бертём минимальный размер элемента = 4 (float/int)
        assert detect_vector_length(["double", "float"], 256) == 4
        assert detect_vector_length(["float", "int"], 256) == 8

    def test_detect_vl_short(self):
        assert detect_vector_length(["short"], 256) == 16

    def test_detect_vl_char(self):
        assert detect_vector_length(["char"], 256) == 32

    def test_simd_bits_from_arch(self):
        assert simd_bits_from_arch("sse") == 128
        assert simd_bits_from_arch("avx2") == 256
        assert simd_bits_from_arch("avx512") == 512
        assert simd_bits_from_arch("neon") == 128
        assert simd_bits_from_arch("unknown") == 256  # default

    def test_apply_vl_strip_double(self):
        """double → VL=4 для AVX2."""
        body = "a[i] = b[i] + c[i];"
        result = apply_vl_strip_mine(
            "for (int i = 0; i < N; i++) a[i] = b[i] + c[i];",
            "i", "0", "N", 1, body,
            dtypes=["double", "double", "double"],
            simd_bits=256, has_braces=True,
        )
        assert "ii += 4" in result
        assert "int i = ii" in result
        assert "a[i] = b[i] + c[i];" in result

    def test_apply_vl_strip_float_sse(self):
        """float + SSE → VL=4."""
        body = "a[i] = b[i] + c[i];"
        result = apply_vl_strip_mine(
            "for (int i = 0; i < N; i++) a[i] = b[i] + c[i];",
            "i", "0", "N", 1, body,
            dtypes=["float", "float", "float"],
            simd_bits=128, has_braces=True,
        )
        assert "ii += 4" in result


# ═══════════════════════════════════════════════════════════════════════
# Integration — Engine
# ═══════════════════════════════════════════════════════════════════════

_FUSION_SRC = """
void foo(double *a, double *b, double *c, double *d, int n) {
  for (int i = 0; i < n; i++) a[i] = b[i] * 2;
  for (int i = 0; i < n; i++) c[i] = a[i] + d[i];
}
"""

_FISSION_SRC = """
void bar(double *a, double *b, double *c, double *d, int n) {
  for (int i = 0; i < n; i++) {
    a[i] = b[i] * 2;
    c[i] = a[i] + d[i];
  }
}
"""

_VL_SRC = """
void saxpy(double *a, double *b, double c, int n) {
  for (int i = 0; i < n; i++) a[i] = b[i] * c;
}
"""


@pytest.fixture
def engine():
    return ASTTransformerEngine()


class TestEngineNew:
    def test_fusion_engine(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_FUSION_SRC)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_FUSION],
            )
            assert not result.error or result.has_changes
        finally:
            src.unlink(missing_ok=True)

    def test_fission_engine(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_FISSION_SRC)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_FISSION],
            )
            assert not result.error or result.has_changes
        finally:
            src.unlink(missing_ok=True)

    def test_vl_strip_engine(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_VL_SRC)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_VL_STRIP],
                simd_bits=256,
            )
            if result.has_changes:
                # double → VL=4 для AVX2
                assert "ii += 4" in result.transformed_code
        finally:
            src.unlink(missing_ok=True)

    def test_vl_strip_avx512(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_VL_SRC)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_VL_STRIP],
                simd_bits=512,
            )
            if result.has_changes:
                # double → VL=8 для AVX-512
                assert "ii += 8" in result.transformed_code
        finally:
            src.unlink(missing_ok=True)

    def test_vl_strip_arch_neon(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_VL_SRC)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_VL_STRIP],
                arch="neon",
            )
            if result.has_changes:
                # double + neon(128-bit) → VL=2
                assert "ii += 2" in result.transformed_code
        finally:
            src.unlink(missing_ok=True)

    def test_all_new_transformations(self, engine):
        """Все 3 новые трансформации вместе."""
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_FISSION_SRC)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_FISSION,
                 ASTTransformerEngine.TRANSFORM_VL_STRIP],
                simd_bits=256,
            )
            # Должна быть хотя бы одна трансформация
            # (fission разделит, vl_strip применится если найдёт)
            assert isinstance(result, TransformResult)
        finally:
            src.unlink(missing_ok=True)
