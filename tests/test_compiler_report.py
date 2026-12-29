"""Tests for CompilerReportEngine — parser and issue conversion.

These tests do NOT require a real compiler (g++/clang++).
They test remark parsing and the report-to-issues pipeline using
simulated compiler output.
"""

import pytest

from Backend.compiler_report import (
    CompilerReport,
    CompilerReportEngine,
    VectorizationRemark,
    compiler_evidence_for_loop,
    compiler_report_to_issues,
)


def test_parse_gcc_vectorized() -> None:
    """GCC remark: loop was vectorized."""
    engine = CompilerReportEngine()
    text = "report.cpp:5:17: note: Loop vectorized\n"
    remarks = engine._parse_remarks(text, "GCC")
    assert len(remarks) == 1
    assert remarks[0].kind == "vectorized"
    assert remarks[0].line == 5
    assert "vectorized" in remarks[0].message


@pytest.mark.parametrize('total', [0, 1, 3])
def test_gcc_function_total_is_not_a_loop_scoped_success(total):
    remarks=CompilerReportEngine()._parse_remarks(f'report.cpp:1:6: note: vectorized {total} loops in function.\n','GCC')
    assert remarks[0].kind=='unavailable'


def test_parse_gcc_not_vectorized() -> None:
    """GCC remark: loop was NOT vectorized (with reason)."""
    engine = CompilerReportEngine()
    text = (
        "report.cpp:10:21: note: loop not vectorized: "
        "data dependence\n"
    )
    remarks = engine._parse_remarks(text, "GCC")
    assert len(remarks) == 1
    assert remarks[0].kind == "not_vectorized"
    assert "data dependence" in remarks[0].reason
    assert remarks[0].reason_code == "dependence"


def test_parse_real_gcc_missed_remark_and_normalize_reason() -> None:
    engine = CompilerReportEngine()
    text = (
        "report.cpp:14:5: missed: couldn't vectorize loop\n"
        "report.cpp:14:5: missed: loop not vectorized: possible aliasing\n"
    )

    remarks = engine._parse_remarks(text, "GCC")

    assert [item.kind for item in remarks] == ["not_vectorized", "not_vectorized"]
    assert remarks[1].reason_code == "aliasing"
    assert remarks[0].blocker_code == "unknown"
    assert remarks[1].blocker_code == "possible_aliasing"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("loop not vectorized: possible aliasing", "possible_aliasing"),
        ("value that could not be identified as reduction is used outside the loop",
         "reduction_not_recognized"),
        ("not vectorized: control flow in loop", "complex_control_flow"),
        ("call instruction cannot be vectorized", "unsupported_call"),
        ("not vectorized: non consecutive access", "non_contiguous_access"),
        ("couldn't vectorize loop", "unknown"),
        ("unsafe dependent memory operations in loop", "unknown"),
    ],
)
def test_five_class_blocker_requires_specific_diagnostic(
    message: str, expected: str,
) -> None:
    assert CompilerReportEngine._classify_blocker(message) == expected


def test_parse_gcc_non_vector_remark_ignored() -> None:
    """GCC note that doesn't mention vectorization is still captured."""
    engine = CompilerReportEngine()
    text = "report.cpp:2:1: note: some other optimization remark\n"
    remarks = engine._parse_remarks(text, "GCC")
    assert len(remarks) == 1
    assert remarks[0].kind == "unavailable"


def test_parse_clang_vectorized() -> None:
    """Clang remark: loop was vectorized."""
    engine = CompilerReportEngine()
    text = (
        "report.cpp:7:11: remark: vectorized loop "
        "(vectorization width: 4, interleaved: 2)\n"
    )
    remarks = engine._parse_remarks(text, "Clang")
    assert len(remarks) == 1
    assert remarks[0].kind == "vectorized"
    assert remarks[0].line == 7


def test_parse_clang_not_vectorized() -> None:
    """Clang remark: loop was not vectorized."""
    engine = CompilerReportEngine()
    text = (
        "report.cpp:12:5: remark: loop not vectorized: "
        "could not determine loop bounds\n"
    )
    remarks = engine._parse_remarks(text, "Clang")
    assert len(remarks) == 1
    assert remarks[0].kind == "not_vectorized"


def test_parse_multiple_remarks() -> None:
    """Multiple GCC remarks are all collected."""
    engine = CompilerReportEngine()
    text = (
        "report.cpp:3:9: note: Loop vectorized\n"
        "report.cpp:8:13: note: loop not vectorized: "
        "unsupported pattern\n"
    )
    remarks = engine._parse_remarks(text, "GCC")
    assert len(remarks) == 2
    assert remarks[0].kind == "vectorized"
    assert remarks[1].kind == "not_vectorized"


def test_extract_reason_with_colon() -> None:
    engine = CompilerReportEngine()
    msg = "loop not vectorized: data dependence"
    assert engine._extract_reason(msg) == "data dependence"


def test_extract_reason_no_separator() -> None:
    engine = CompilerReportEngine()
    msg = "Loop vectorized"
    assert engine._extract_reason(msg) == ""


def test_report_properties() -> None:
    report = CompilerReport(
        compiler="GCC",
        flags=("-O3", "-march=native"),
        remarks=[
            VectorizationRemark(line=5, kind="vectorized", message="Loop vectorized"),
            VectorizationRemark(
                line=10, kind="not_vectorized",
                message="loop not vectorized: bad pattern",
            ),
        ],
    )
    assert report.loops_vectorized == 1
    assert report.loops_not_vectorized == 1
    assert report.compile_ok is True
    assert report.compile_error == ""


def test_report_compile_error() -> None:
    report = CompilerReport(
        compiler="GCC",
        flags=("-O3",),
        compile_ok=False,
        compile_error="syntax error",
    )
    assert report.compile_ok is False


def test_report_to_issues_compile_error() -> None:
    """Compilation failure → RPT01 issue."""
    reports = [
        CompilerReport(
            compiler="GCC",
            flags=("-O3",),
            compile_ok=False,
            compile_error="expected ';'",
        )
    ]
    issues = compiler_report_to_issues(reports)
    rpt01 = [i for i in issues if i.category_id == "RPT01"]
    assert len(rpt01) == 1
    assert "GCC" in rpt01[0].title


def test_report_to_issues_no_loops() -> None:
    """No loops detected → RPT02 issue."""
    reports = [
        CompilerReport(
            compiler="Clang",
            flags=("-O3",),
            compile_ok=True,
            remarks=[],
        )
    ]
    issues = compiler_report_to_issues(reports)
    rpt02 = [i for i in issues if i.category_id == "RPT02"]
    assert len(rpt02) == 1
    assert "Clang" in rpt02[0].title


def test_report_to_issues_vectorized() -> None:
    """Vectorized loop → RPT03 issue."""
    reports = [
        CompilerReport(
            compiler="GCC",
                flags=("-O3", "-march=native", "-fopenmp-simd"),
            compile_ok=True,
            remarks=[
                VectorizationRemark(
                    line=5, kind="vectorized",
                    message="Loop vectorized",
                ),
            ],
        )
    ]
    issues = compiler_report_to_issues(reports)
    rpt03 = [i for i in issues if i.category_id == "RPT03"]
    rpt05 = [i for i in issues if i.category_id == "RPT05"]
    assert len(rpt03) == 1
    # RPT05 should not fire when -march=native is present
    assert len(rpt05) == 0


def test_report_to_issues_not_vectorized() -> None:
    """Not-vectorized loop → RPT04 issue."""
    reports = [
        CompilerReport(
            compiler="Clang",
            flags=("-O3", "-march=native", "-fopenmp-simd"),
            compile_ok=True,
            remarks=[
                VectorizationRemark(
                    line=10, kind="not_vectorized",
                    message="loop not vectorized: data dependence",
                    reason="data dependence",
                ),
            ],
        )
    ]
    issues = compiler_report_to_issues(reports)
    rpt04 = [i for i in issues if i.category_id == "RPT04"]
    assert len(rpt04) == 1
    assert "data dependence" in rpt04[0].detail


def test_report_to_issues_missing_flags() -> None:
    """Missing -march=native → RPT05 issue."""
    reports = [
        CompilerReport(
            compiler="GCC",
            flags=("-O3",),
            compile_ok=True,
            remarks=[
                VectorizationRemark(
                    line=5, kind="vectorized",
                    message="Loop vectorized",
                ),
            ],
        )
    ]
    issues = compiler_report_to_issues(reports)
    rpt05 = [i for i in issues if i.category_id == "RPT05"]
    assert len(rpt05) == 1
    assert "-march=native" in rpt05[0].detail or "march" in rpt05[0].detail


def test_compiler_report_slots() -> None:
    """Verify dataclass slots work (no __dict__)."""
    report = CompilerReport(compiler="GCC", flags=("-O3",))
    assert report.__slots__ is not None


def test_compiler_evidence_is_loop_scoped_and_keeps_raw_reason() -> None:
    reports = [
        CompilerReport(
            compiler="GCC",
            flags=("-O3",),
            remarks=[
                VectorizationRemark(
                    line=5, kind="not_vectorized",
                    message="loop not vectorized: possible aliasing",
                    reason="possible aliasing", reason_code="aliasing",
                ),
                VectorizationRemark(
                    line=20, kind="vectorized", message="loop vectorized",
                ),
            ],
        ),
        CompilerReport(
            compiler="Clang",
            flags=("-O3",),
            remarks=[
                VectorizationRemark(
                    line=5, kind="not_vectorized",
                    message="loop not vectorized: control flow",
                    reason="control flow", reason_code="branching",
                ),
            ],
        ),
    ]

    evidence = compiler_evidence_for_loop(reports, start_line=4, end_line=8)

    assert evidence["normalized_obstacles"] == ["aliasing", "branching"]
    assert evidence["normalized_blockers"] == [
        "complex_control_flow", "possible_aliasing"
    ]
    assert [item["status"] for item in evidence["compilers"]] == [
        "not_vectorized", "not_vectorized"
    ]
    assert evidence["compilers"][0]["reasons"][0]["detail"] == "possible aliasing"
    assert all(
        reason["line"] == 5
        for compiler in evidence["compilers"]
        for reason in compiler["reasons"]
    )


def test_wrapper_does_not_add_duplicate_main() -> None:
    wrapped = CompilerReportEngine()._wrap_code("int main() { return 0; }")
    assert wrapped.count("int main()") == 1
