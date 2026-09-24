"""Tests for RuntimeVerifier.

Runtime верификация требует реального компилятора (g++/clang++).
Тесты проверяют как успешный путь, так и элегантную деградацию
при отсутствии компилятора.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from Backend.verification.runtime_check import (
    RuntimeVerifier, RuntimeVerificationResult, SizeResult,
)
from Backend.transformer.engine import ASTTransformerEngine


# ═══════════════════════════════════════════════════════════════════════
# Unit — RuntimeVerifier result types
# ═══════════════════════════════════════════════════════════════════════

class TestResultTypes:
    def test_size_result_defaults(self):
        sr = SizeResult(config="GCC -O3")
        assert sr.config == "GCC -O3"
        assert sr.compiled is False
        assert sr.passed is False

    def test_runtime_verification_result_defaults(self):
        rvr = RuntimeVerificationResult()
        assert rvr.passed is False
        assert rvr.could_test is False
        assert rvr.mismatches == 0
        assert rvr.max_abs_diff == 0.0

    def test_summary_could_not_test(self):
        rvr = RuntimeVerificationResult(could_test=False, explanation="no compiler")
        assert "Runtime не проверялся" in rvr.summary

    def test_summary_passed(self):
        rvr = RuntimeVerificationResult(
            passed=True, could_test=True,
            sizes=[SizeResult(config="gcc", compiled=True, ran=True, passed=True)],
        )
        assert "✓" in rvr.summary

    def test_summary_failed(self):
        rvr = RuntimeVerificationResult(
            passed=False, could_test=True,
            mismatches=42, max_abs_diff=1e-5,
        )
        assert "✗" in rvr.summary
        assert "42" in rvr.summary


# ═══════════════════════════════════════════════════════════════════════
# Integration — RuntimeVerifier
# ═══════════════════════════════════════════════════════════════════════

_COPY_KERNEL = """\
void copy(double *a, double *b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = b[i];
    }
}
"""

_DAXPY_KERNEL = """\
void daxpy(double *a, double *b, double c, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = a[i] + c * b[i];
    }
}
"""

_SUM_REDUCTION_KERNEL = """\
double sum(double *a, int n) {
    double s = 0.0;
    for (int i = 0; i < n; i++) {
        s += a[i];
    }
    return s;
}
"""


class TestRuntimeVerifier:
    def test_sanitizer_boundary_mismatch_is_a_real_failed_check(self, monkeypatch):
        verifier = RuntimeVerifier()
        monkeypatch.setattr(
            verifier._benchmark,
            "run",
            lambda original, optimized: {
                "success": True,
                "validation_passed": False,
                "failure_stage": "sanitizer_correctness",
                "results": [],
                "sanitizers": [{
                    "config": "g++ ASan",
                    "valid": False,
                    "mismatches": 3,
                    "max_abs_diff": 0.25,
                    "cases": [],
                }],
            },
        )

        result = verifier.verify(_COPY_KERNEL, _COPY_KERNEL)

        assert result.could_test is True
        assert result.passed is False
        assert result.mismatches == 3
        assert result.max_abs_diff == 0.25
        assert result.sizes[0].config == "g++ ASan"

    def test_identical_code_passes(self):
        """Одинаковый код должен пройти верификацию."""
        verifier = RuntimeVerifier()
        result = verifier.verify(_COPY_KERNEL, _COPY_KERNEL)
        # Может не быть компилятора — это ожидаемо
        if result.could_test:
            assert result.passed, f"Одинаковый код не прошёл: {result.explanation}"
        else:
            # Если нет компилятора — это нормально для CI
            pytest.skip(f"Runtime проверка не выполнена: {result.explanation}")

    def test_nonvoid_identical(self):
        """Функция с return тоже должна проходить."""
        verifier = RuntimeVerifier()
        result = verifier.verify(_SUM_REDUCTION_KERNEL, _SUM_REDUCTION_KERNEL)
        if result.could_test:
            assert result.passed

    def test_known_bad_code_fails(self):
        """Заведомо неверный код должен фейлиться."""
        verifier = RuntimeVerifier()
        # Меняем + на - — результат будет другим
        bad = _DAXPY_KERNEL.replace("a[i] + c * b[i]", "a[i] - c * b[i]")
        result = verifier.verify(_DAXPY_KERNEL, bad)
        if result.could_test:
            assert not result.passed, "Разный код прошёл проверку!"
            assert result.mismatches > 0

    def test_file_not_found_graceful(self):
        """При отсутствии файла — элегантная ошибка."""
        verifier = RuntimeVerifier()
        result = verifier.verify("dangling reference", "also dangling")
        assert not result.could_test

    def test_strip_mine_then_verify(self):
        """Применить strip-mining и проверить runtime."""
        engine = ASTTransformerEngine()
        result = engine.transform_text(
            _COPY_KERNEL,
            [ASTTransformerEngine.TRANSFORM_STRIP_MINE],
            strip_mine_factor=64,
        )
        assert result.success or not result.error

        if result.has_changes:
            verifier = RuntimeVerifier()
            vr = verifier.verify(_COPY_KERNEL, result.transformed_code)
            if vr.could_test:
                assert vr.passed, (
                    f"Strip-mine сломал код: {vr.explanation}"
                )

    def test_interchange_then_verify(self):
        """Interchange + runtime verify на 2D perfect nest."""
        _MATMUL = """\
void matmul(double *a, double *b, double *c, int n) {
    for (int i = 0; i < n; i++) {
        for (int j = 0; j < n; j++) {
            c[i * n + j] = a[i * n + j] + b[i * n + j];
        }
    }
}
"""
        engine = ASTTransformerEngine()
        result = engine.transform_text(
            _MATMUL,
            [ASTTransformerEngine.TRANSFORM_INTERCHANGE],
        )

        if result.has_changes:
            verifier = RuntimeVerifier()
            vr = verifier.verify(_MATMUL, result.transformed_code)
            if vr.could_test:
                assert vr.passed, (
                    f"Interchange сломал код: {vr.explanation}"
                )
