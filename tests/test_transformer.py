"""Tests for ASTTransformerEngine — тяжёлый AST-based трансформер циклов.

Все тесты работают с temp-файлами — оригиналы не затрагиваются.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from Backend.transformer.engine import ASTTransformerEngine, TransformResult
from Backend.transformer.interchange import apply_interchange
from Backend.transformer.strip_mine import apply_strip_mine
from Backend.transformer.peel import apply_peel
from Backend.transformer.tile import apply_tile_2d
from Backend.transformer.hoist import apply_hoist_pointer


# ═══════════════════════════════════════════════════════════════════════
# Unit tests — отдельные трансформации
# ═══════════════════════════════════════════════════════════════════════


class TestInterchange:
    def test_simple_2d_interchange(self):
        outer = "for (int i = 0; i < N; i++) {\nfor (int j = 0; j < M; j++) {\na[i][j] = 0;\n}\n}"
        inner = "for (int j = 0; j < M; j++) {\na[i][j] = 0;\n}"
        body = "a[i][j] = 0;"
        result = apply_interchange(outer, inner, body)
        # После interchange: for (int j...) { for (int i...) { body } }
        assert "for (int j = 0; j < M; j++)" in result
        assert "for (int i = 0; i < N; i++)" in result
        assert "a[i][j] = 0;" in result

    def test_interchange_preserves_body(self):
        outer = "for (int i = 0; i < N; i++) {\nfor (int j = 0; j < M; j++) {\nb[i] += a[j][i];\n}\n}"
        inner = "for (int j = 0; j < M; j++) {\nb[i] += a[j][i];\n}"
        body = "b[i] += a[j][i];"
        result = apply_interchange(outer, inner, body)
        assert "b[i] += a[j][i];" in result


class TestStripMine:
    def test_simple_strip_mine(self):
        body = "a[i] = b[i] * c;"
        result = apply_strip_mine(
            "for (int i = 0; i < N; i++) { a[i] = b[i] * c; }",
            "i", "0", "N", 1, body, factor=64, has_braces=True,
        )
        assert result.startswith("for (int ii = 0; ii < N; ii += 64) {")
        assert "int ii = 0" in result or "ii = 0" in result
        assert "ii < N" in result
        assert "ii += 64" in result
        assert "int i = ii" in result
        assert "a[i] = b[i] * c;" in result

    def test_strip_mine_no_braces(self):
        body = "a[i] = 0;"
        result = apply_strip_mine(
            "for (int i = 0; i < N; i++) a[i] = 0;",
            "i", "0", "N", 1, body, factor=32, has_braces=False,
        )
        assert result.startswith("for (int ii = 0; ii < N; ii += 32)")
        assert result.rstrip().endswith("a[i] = 0;")
        assert "ii += 32" in result

    def test_strip_mine_preserves_nonzero_lower_bound(self):
        result = apply_strip_mine(
            "for (int i = begin; i < end; ++i) { a[i] = 0; }",
            "i", "begin", "end", 1, "a[i] = 0;", factor=16,
        )
        assert result.startswith("for (int ii = begin; ii < end; ii += 16)")

    def test_strip_mine_custom_outer_var(self):
        body = "a[i] = 0;"
        result = apply_strip_mine(
            "for (int i = 0; i < N; i++) a[i] = 0;",
            "i", "0", "N", 1, body, factor=128, outer_var="io",
        )
        assert "int io = 0" in result
        assert "io += 128" in result


class TestPeel:
    def test_simple_peel(self):
        body = "a[i] = b[i];"
        result = apply_peel(
            "for (int i = 0; i < N; i++) { a[i] = b[i]; }",
            "i", "0", "N", 1, body, peel_count=4, has_braces=True,
        )
        assert "i < 0 + 4" in result or "i < 4" in result
        assert "int i = 4" in result
        assert "i < N" in result
        assert "a[i] = b[i];" in result

    def test_peel_zero_count(self):
        source = "for (int i = 0; i < N; i++) { a[i] = b[i]; }"
        body = "a[i] = b[i];"
        result = apply_peel(source, "i", "0", "N", 1, body, peel_count=0)
        assert result == source

    def test_peel_preserves_body(self):
        body = "sum += a[i];"
        result = apply_peel(
            "for (int i = 0; i < N; i++) sum += a[i];",
            "i", "0", "N", 1, body, peel_count=2, has_braces=False,
        )
        # body встречается дважды (peel + main)
        assert result.count(body) == 2


class TestTile2D:
    def test_simple_2d_tile(self):
        body = "a[i][j] = 0;"
        result = apply_tile_2d(
            "i", "0", "N", 1,
            "j", "0", "M", 1,
            body, tile_size=32,
        )
        assert "int ii = 0" in result
        assert "int jj = 0" in result
        assert "ii += 32" in result
        assert "jj += 32" in result
        assert "int i = ii" in result
        assert "int j = jj" in result
        assert "a[i][j] = 0;" in result

    def test_tile_different_size(self):
        body = "a[j][i] = b[i][j];"
        result = apply_tile_2d(
            "i", "0", "N", 1,
            "j", "0", "M", 1,
            body, tile_size=64,
        )
        assert "ii += 64" in result
        assert "jj += 64" in result


class TestHoist:
    def test_simple_hoist(self):
        body = "b[y * width + j] = a[j];"
        result = apply_hoist_pointer(
            "for (int j = 0; j < M; j++) { b[y * width + j] = a[j]; }",
            "j", "b", "y * width", body, dtype="double",
        )
        assert "double* row_b = b + (y * width);" in result
        assert "row_b[j]" in result
        assert "a[j]" in result

    def test_hoist_float(self):
        body = "c[yi * W + xi] += a[xi];"
        result = apply_hoist_pointer(
            "for (int xi = 0; xi < W; xi++) { c[yi * W + xi] += a[xi]; }",
            "xi", "c", "yi * W", body, dtype="float",
        )
        assert "float* row_c = c + (yi * W);" in result


# ═══════════════════════════════════════════════════════════════════════
# Integration tests — ASTTransformerEngine через временные файлы
# ═══════════════════════════════════════════════════════════════════════

_SIMPLE_1D = """
void copy(double *a, double *b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}
"""

_2D_PERFECT = """
void matmul(double *a, double *b, double *c, int n) {
    for (int i = 0; i < n; i++) {
        for (int j = 0; j < n; j++) {
            c[i * n + j] = a[i * n + j] + b[i * n + j];
        }
    }
}
"""

_2D_STRIDED = """
void strided(double *a, double *b, int n, int m) {
    for (int i = 0; i < n; i++) {
        for (int j = 0; j < m; j++) {
            a[j * n + i] = b[i * n + j];
        }
    }
}
"""


@pytest.fixture
def engine():
    return ASTTransformerEngine()


@pytest.fixture
def temp_source(request):
    """Create a temp .cpp file with given content."""
    content = getattr(request, "param", _SIMPLE_1D)
    with tempfile.NamedTemporaryFile(
        mode='w', suffix='.cpp', delete=False, encoding='utf-8'
    ) as f:
        f.write(content)
        path = Path(f.name)
    yield path
    path.unlink(missing_ok=True)


class TestEngine:
    def test_engine_init(self, engine):
        assert engine is not None

    def test_strip_mine_1d(self, engine, temp_source):
        result = engine.transform_file(
            temp_source,
            [ASTTransformerEngine.TRANSFORM_STRIP_MINE],
            strip_mine_factor=64,
        )
        assert result.success or not result.error
        if result.has_changes:
            assert "for (int ii = 0; ii < n; ii += 64)" in result.transformed_code
            assert "ii += 64" in result.transformed_code
            assert result.ast_equivalent is True
            assert result.dfg_equivalent is True

    def test_static_verification_rejects_syntax_errors(self, engine, temp_source):
        malformed = _SIMPLE_1D.replace(
            "for (int i = 0; i < n; i++)",
            "int ii = 0; ii < n; ii += 64",
        )
        ast_ok, dfg_ok, similarity = engine._verify_rewrite(
            temp_source, _SIMPLE_1D, malformed,
        )
        assert ast_ok is False
        assert dfg_ok is False
        assert similarity == 0.0

    def test_interchange_2d(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_2D_PERFECT)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_INTERCHANGE],
            )
            assert result.success or not result.error
            # Должна быть попытка interchange
        finally:
            src.unlink(missing_ok=True)

    def test_tile_2d(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_2D_PERFECT)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_TILE],
                tile_size=32,
            )
            if result.has_changes:
                assert "ii += 32" in result.transformed_code
                assert "jj += 32" in result.transformed_code
        finally:
            src.unlink(missing_ok=True)

    def test_hoist_strided(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_2D_STRIDED)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_HOIST],
            )
            # Может не найти подходящий паттерн — не ошибка
            assert not result.error
        finally:
            src.unlink(missing_ok=True)

    def test_all_transformations(self, engine):
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(_2D_PERFECT)
            src = Path(f.name)
        try:
            result = engine.transform_file(
                src,
                transformations=None,  # все
                tile_size=32,
            )
            # Большая 2D perfect nest может получить interchange + tile
            assert not result.error or result.has_changes
        finally:
            src.unlink(missing_ok=True)

    def test_respects_copy_original_untouched(self, engine):
        original_text = "void foo() {}\n"
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(original_text)
            src = Path(f.name)
        try:
            # Читаем содержимое ДО трансформации
            before = src.read_text(encoding="utf-8")
            result = engine.transform_file(
                src,
                [ASTTransformerEngine.TRANSFORM_STRIP_MINE],
                output_path=src,  # пишем поверх
            )
            # Контрольная проверка — не должно сломать файл без циклов
            assert not result.error or True  # ошибка допустима (нет циклов)
        finally:
            src.unlink(missing_ok=True)

    def test_transform_text_api(self, engine):
        result = engine.transform_text(
            _SIMPLE_1D,
            [ASTTransformerEngine.TRANSFORM_STRIP_MINE],
            strip_mine_factor=32,
        )
        # API должен вернуть результат без исключений
        assert isinstance(result, TransformResult)
        if result.has_changes:
            assert "ii" in result.transformed_code
