from pathlib import Path

import pytest

from Backend.analyzer import (
    AnalyzerConfigurationError,
    AnalyzerEngine,
    CppParseError,
)
from Backend.app import _run_isolated_analysis


pytestmark = pytest.mark.integration


def analyze_source(tmp_path: Path, source: str):
    path = tmp_path / "kernel.cpp"
    path.write_text(source, encoding="utf-8")
    try:
        return AnalyzerEngine().analyze(path)
    except AnalyzerConfigurationError as exc:
        pytest.skip(str(exc))


def test_analyzer_detects_sequential_access(tmp_path) -> None:
    result = analyze_source(
        tmp_path,
        """
void process(double* source, double* dest, int width, int height) {
    for (int i = 0; i < width * height; ++i) {
        dest[i] = source[i] * 2.0;
    }
}
""",
    )
    # Новый пайплайн выдаёт Bytes/iter-метрику и рекомендацию (SIMD aligned или parallel for)
    assert any(m.name in ("Bytes/iter", "Bandwidth") for m in result.metrics)
    assert any(i.category_id in ("PAR_FOR_01", "PRAGMA_SIMD_ALI01", "PRAGMA_SIMD01")
               for i in result.issues)


def test_analyzer_detects_shifted_dependency(tmp_path) -> None:
    result = analyze_source(
        tmp_path,
        """
void process(double* source, double* dest, int width, int height) {
    for (int i = 1; i < width; ++i) {
        dest[i] = dest[i - 1] + source[i];
    }
}
""",
    )
    # Новый пайплайн детектит recurrence (a[i] = a[i-1] + ...) через pattern-matcher
    assert any(i.category_id == "PAR_NO_02" for i in result.issues)


def test_existing_simd_pragma_is_recognized(tmp_path) -> None:
    result = analyze_source(
        tmp_path,
        """
void process(double* source, double* dest, int width, int height) {
    #pragma omp simd
    for (int i = 0; i < width; ++i) {
        dest[i] = source[i];
    }
}
""",
    )
    simd_lines = [
        issue.line for issue in result.issues if issue.category_id == "SIMD01"
    ]
    assert 4 not in simd_lines


def test_invalid_cpp_is_rejected(tmp_path) -> None:
    with pytest.raises(CppParseError):
        analyze_source(tmp_path, "void process( { this is not C++; }")


def test_analysis_can_run_in_isolated_process(tmp_path) -> None:
    path = tmp_path / "isolated.cpp"
    path.write_text(
        """
void process(double* source, double* dest, int width, int height) {
    for (int i = 0; i < width; ++i) dest[i] = source[i];
}
""",
        encoding="utf-8",
    )
    result = _run_isolated_analysis(
        path, annotate=True, mode="annotate", levels={1, 2, 3, 4, 5, 6, 7}, timeout=10,
    )
    # Новый пайплайн: проверяем что есть metrics и issues
    assert any(m["name"] in ("Bytes/iter", "Bandwidth") for m in result["metrics"])
