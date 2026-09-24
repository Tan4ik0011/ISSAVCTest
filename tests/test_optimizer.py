from Backend.models import AnalysisIssue
from Backend.optimizer import OptimizerEngine


def test_optimizer_adds_comments_without_changing_source_lines() -> None:
    code = "void f() {\n    for (int i = 0; i < 10; ++i) {}\n}\n"
    issue = AnalysisIssue(
        line=2,
        category_id="SIMD01",
        title="Review SIMD",
        detail="No pragma",
        severity="LOW",
        recommendation="Validate dependencies before adding a pragma.",
    )

    annotated, diff = OptimizerEngine().annotate(code, [issue])

    assert "// HPC Analyzer [LOW/SIMD01]" in annotated
    assert "    for (int i = 0; i < 10; ++i) {}" in annotated
    assert "--- original.cpp" in diff
    assert "+++ annotated.cpp" in diff


def test_optimizer_can_be_disabled() -> None:
    code = "void f() {}\n"
    annotated, diff = OptimizerEngine().annotate(code, [], enabled=False)
    assert annotated == code
    assert diff == ""


def test_rewrite_applies_auto_safe_suggestions() -> None:
    code = "void f() {\n    for (int i = 0; i < 10; ++i) {}\n}\n"
    issue = AnalysisIssue(
        line=2,
        category_id="SIMD01",
        title="SIMD not requested",
        detail="No pragma",
        severity="LOW",
        recommendation="Add #pragma omp simd.",
        original_fragment="    for (int i = 0; i < 10; ++i) {}",
        suggested_rewrite="    #pragma omp simd\n    for (int i = 0; i < 10; ++i) {}",
        auto_safe=True,
    )

    rewritten, diff = OptimizerEngine().rewrite(code, [issue])

    assert "#pragma omp simd" in rewritten
    assert "    for (int i = 0; i < 10; ++i) {}" in rewritten
    assert "--- original.cpp" in diff
    assert "+++ rewritten.cpp" in diff


def test_rewrite_skips_unsafe_by_default() -> None:
    code = "void process(double* a, double* b, int n) {}\n"
    issue = AnalysisIssue(
        line=1,
        category_id="PERF01",
        title="Pointer aliasing",
        detail="Multiple pointers without restrict",
        severity="MEDIUM",
        recommendation="Add __restrict.",
        original_fragment="void process(double* a, double* b, int n)",
        suggested_rewrite="void process(double* __restrict a, double* __restrict b, int n)",
        auto_safe=False,
    )

    rewritten, diff = OptimizerEngine().rewrite(code, [issue], apply_unsafe=False)

    # The code itself should NOT be modified — no __restrict in actual code lines
    assert "double* __restrict" not in rewritten.split("//")[0]
    # But an annotation comment should be added
    assert "// HPC Analyzer [MEDIUM/PERF01]" in rewritten


def test_rewrite_applies_unsafe_when_allowed() -> None:
    code = "void process(double* a, double* b, int n) {}\n"
    issue = AnalysisIssue(
        line=1,
        category_id="PERF01",
        title="Pointer aliasing",
        detail="Multiple pointers without restrict",
        severity="MEDIUM",
        recommendation="Add __restrict.",
        original_fragment="void process(double* a, double* b, int n)",
        suggested_rewrite="void process(double* __restrict a, double* __restrict b, int n)",
        auto_safe=False,
    )

    rewritten, diff = OptimizerEngine().rewrite(code, [issue], apply_unsafe=True)

    assert "__restrict" in rewritten
    assert "double* __restrict a" in rewritten
    assert "double* __restrict b" in rewritten


def test_rewrite_annotates_issues_without_fix() -> None:
    code = "void f() {\n    for (int i = 0; i < 10; ++i) {}\n}\n"
    issue = AnalysisIssue(
        line=2,
        category_id="DEP01",
        title="Possible dependency",
        detail="Conservative check",
        severity="HIGH",
        recommendation="Review dependencies.",
    )

    rewritten, diff = OptimizerEngine().rewrite(code, [issue])

    assert "// HPC Analyzer [HIGH/DEP01]" in rewritten
    assert "for (int i = 0; i < 10; ++i)" in rewritten


def test_rewrite_empty_issues() -> None:
    code = "void f() {}\n"
    rewritten, diff = OptimizerEngine().rewrite(code, [])
    assert rewritten == code
    assert diff == ""
