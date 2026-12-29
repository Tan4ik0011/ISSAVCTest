"""Meaningful rejection and deterministic rewrite cases for the strict branch template."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest

from Backend.checked_transformations import (
    BRANCH_TO_CONDITIONAL,
    ALIAS_VERSIONING,
    INVARIANT_HOIST,
    SPLIT_FIXED_ELEMENT,
    PlanRejected,
    REGISTERED_TEMPLATES,
    apply_checked_plan,
    discover_branch_plans,
    discover_checked_plans,
    parse_transformation_plan,
)


SOURCE = """// π checks UTF-8 byte offsets.
void choose(double* out, const double* a, const double* b, int n) {
    for (int i = 0; i < n; ++i) {
        if (a[i] > 0.0) out[i] = a[i]; else out[i] = b[i];
    }
}
"""


def test_discovered_plan_rewrites_only_selected_branch_and_is_deterministic():
    plans = discover_branch_plans(SOURCE)
    assert len(plans) == 1
    first = apply_checked_plan(SOURCE, plans[0])
    second = apply_checked_plan(SOURCE, plans[0])
    assert first == second
    original = SOURCE.encode("utf-8")
    candidate = first.code.encode("utf-8")
    assert candidate == (
        original[:first.start_byte]
        + first.replacement_fragment.encode("utf-8")
        + original[first.end_byte:]
    )
    assert "out[i] = (a[i] > 0.0 ? a[i] : b[i]);" in first.code


def test_stale_source_and_unknown_template_fail_closed():
    plan = discover_branch_plans(SOURCE)[0]
    with pytest.raises(PlanRejected, match="source changed") as stale:
        apply_checked_plan(SOURCE + "\n", plan)
    assert stale.value.code == "stale_source"
    with pytest.raises(PlanRejected, match="unsupported template") as unknown:
        apply_checked_plan(SOURCE, replace(plan, template_id="arbitrary_cpp"))
    assert unknown.value.code == "unknown_template"
    assert plan.template_id == BRANCH_TO_CONDITIONAL


def test_untrusted_plan_schema_rejects_code_and_malformed_offsets():
    plan = discover_branch_plans(SOURCE)[0]
    payload = {
        "template_id": plan.template_id,
        "source_sha256": plan.source_sha256,
        "loop_offset": plan.loop_offset,
        "node_offset": plan.node_offset,
    }
    assert parse_transformation_plan(payload) == plan
    with pytest.raises(PlanRejected) as raw_code:
        parse_transformation_plan({**payload, "cpp": "out[i] = 0;"})
    assert raw_code.value.code == "plan_structure"
    with pytest.raises(PlanRejected) as bad_offset:
        parse_transformation_plan({**payload, "node_offset": True})
    assert bad_offset.value.code == "plan_structure"


@pytest.mark.parametrize("source", [
    SOURCE.replace("out[i] = b[i]", "out[i] = b[i + 1]"),
    SOURCE.replace("out[i] = b[i]", "out[i] += b[i]"),
    SOURCE.replace("const double* b", "double* b").replace("out[i] = b[i]", "b[i] = out[i]"),
    SOURCE.replace("out[i] = b[i]", "out[i] = 0.0"),
    "double expensive(double);\n" + SOURCE.replace("out[i] = b[i]", "out[i] = expensive(b[i])"),
    SOURCE.replace("const double* a", "const volatile double* a"),
    SOURCE.replace("else out[i] = b[i];", "else { out[i] = b[i]; }"),
])
def test_unsupported_semantics_offer_no_plan(source):
    assert discover_branch_plans(source) == ()


def test_two_loops_are_distinct_and_exact_target_is_used():
    source = SOURCE.replace("    }\n}", "    }\n    for (int j = 0; j < n; ++j) {\n        if (a[j] < 0.0) out[j] = a[j]; else out[j] = b[j];\n    }\n}")
    plans = discover_branch_plans(source)
    assert len(plans) == 2
    result = apply_checked_plan(source, plans[1])
    assert "if (a[i] > 0.0)" in result.code
    assert "out[j] = (a[j] < 0.0 ? a[j] : b[j]);" in result.code


def test_macro_definition_is_rejected():
    source = "#define POSITIVE(x) ((x) > 0.0)\n" + SOURCE
    with pytest.raises(PlanRejected) as failure:
        discover_branch_plans(source)
    assert failure.value.code == "preprocessor"


def test_catalog_can_offer_multiple_templates_for_one_loop():
    source = (
        "void f(int* out, const int* src, int x, int y, int n) {"
        "for (int i=0; i<n; ++i) { out[i] = src[i] * (x*y); }}"
    )
    plans = discover_checked_plans(source)
    assert {item.template_id for item in plans} == {ALIAS_VERSIONING, INVARIANT_HOIST}
    assert {item.template_id for item in REGISTERED_TEMPLATES} == {
        BRANCH_TO_CONDITIONAL, ALIAS_VERSIONING, INVARIANT_HOIST,
        SPLIT_FIXED_ELEMENT,
    }
    assert all(apply_checked_plan(source, plan).code != source for plan in plans)


@pytest.mark.parametrize("compiler", ["g++", "clang++"])
def test_original_and_rewrite_match_on_boundary_and_alias_inputs(compiler, tmp_path: Path):
    executable = shutil.which(compiler)
    if executable is None:
        pytest.skip(f"{compiler} is unavailable")
    plan = discover_branch_plans(SOURCE)[0]
    original = SOURCE.replace("void choose(", "void original(")
    candidate = apply_checked_plan(SOURCE, plan).code.replace("void choose(", "void transformed(")
    harness = r"""
#include <vector>
#include <cstring>
#include <cstdio>
int main() {
    for (int n : {0, 1, 2, 17, 64}) {
        for (int mode = 0; mode < 6; ++mode) {
            std::vector<double> before(4*n+16), after(4*n+16);
            for (size_t k = 0; k < before.size(); ++k)
                before[k] = (k%7 == 0) ? -double(k+1) : double(k+1);
            after = before;
            int a = 0, b = n+2, out = 2*n+4;
            if (mode == 1) out = a;
            if (mode == 2) out = b;
            if (mode == 3) out = a+1;
            if (mode == 4) out = b+1;
            if (mode == 5) out = a = b = 0;
            original(before.data()+out, before.data()+a, before.data()+b, n);
            transformed(after.data()+out, after.data()+a, after.data()+b, n);
            if (std::memcmp(before.data(), after.data(), before.size()*sizeof(double))) {
                std::printf("mismatch n=%d mode=%d\n", n, mode);
                return 1;
            }
        }
    }
    return 0;
}
"""
    source_file = tmp_path / "branch_probe.cpp"
    binary = tmp_path / "branch_probe"
    source_file.write_text(original + candidate + harness, encoding="utf-8")
    subprocess.run(
        [executable, "-std=c++17", "-O3", str(source_file), "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=10)
