"""Tests for CLI commands: scan, analyze --pr-format."""

from pathlib import Path

import pytest

from Backend.main import _format_pr_comment, _scan_directory
from Backend.models import AnalysisResult, AnalysisIssue


def test_scan_directory_finds_cpp(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "kernel.cpp").write_text("void f() {}", encoding="utf-8")
    (tmp_path / "src" / "helper.cc").write_text("void g() {}", encoding="utf-8")
    (tmp_path / "README.md").write_text("# docs", encoding="utf-8")
    (tmp_path / "src" / ".git").mkdir()
    (tmp_path / "src" / ".git" / "config").write_text("", encoding="utf-8")

    files = _scan_directory(tmp_path, [".cpp", ".cc", ".cxx"])
    assert len(files) == 2
    assert any(f.suffix == ".cpp" for f in files)
    assert any(f.suffix == ".cc" for f in files)


def test_scan_directory_skips_hidden(tmp_path: Path) -> None:
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "secret.cpp").write_text("", encoding="utf-8")
    files = _scan_directory(tmp_path, [".cpp"])
    assert len(files) == 0


def test_pr_format_empty(tmp_path: Path) -> None:
    result = AnalysisResult(annotated_code="")
    md = _format_pr_comment([(tmp_path / "test.cpp", result)])
    assert "HPC Kernel Analyzer" in md
    assert "test.cpp" in md
    assert "0 замечаний" in md or "0 циклов" in md


def test_pr_format_with_issues(tmp_path: Path) -> None:
    result = AnalysisResult(
        annotated_code="void f() {}",
        issues=[
            AnalysisIssue(
                line=5,
                category_id="PRAGMA_SIMD01",
                title="OpenMP SIMD",
                detail="Add simd",
                severity="LOW",
                recommendation="#pragma omp simd",
                auto_safe=True,
            ),
            AnalysisIssue(
                line=8,
                category_id="PAR_NO_01",
                title="Forbidden",
                detail="Dependence",
                severity="MEDIUM",
                auto_safe=False,
            ),
        ],
    )
    md = _format_pr_comment([(tmp_path / "kernel.cpp", result)])
    assert "PRAGMA_SIMD01" in md
    assert "PAR_NO_01" in md
    assert "AUTO" in md
    assert "REVIEW" in md
    assert "#pragma omp simd" in md or "omp simd" in md or md.count("##") >= 1
