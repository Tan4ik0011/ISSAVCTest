"""The guarded source-loop template must preserve overlap semantics."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest

from Backend.checked_transformations import (
    ALIAS_VERSIONING, PlanRejected, apply_checked_plan,
    discover_alias_plans, parse_transformation_plan,
)


SOURCE = """// π verifies byte offsets before the loop.
void axpy(double* out, const double* a, const double* b, double alpha, int n) {
    for (int i = 0; i < n; ++i) {
        out[i] = a[i] + alpha * b[i];
    }
}
"""


def test_plan_proves_all_regions_and_preserves_exact_scalar_loop():
    plans = discover_alias_plans(SOURCE)
    assert len(plans) == 1
    plan = plans[0]
    assert plan.template_id == ALIAS_VERSIONING
    assert plan.guarded_sources == ("a", "b")
    result = apply_checked_plan(SOURCE, plan)
    assert result == apply_checked_plan(SOURCE, plan)
    assert result.code.encode("utf-8") == (
        SOURCE.encode("utf-8")[:result.start_byte]
        + result.replacement_fragment.encode("utf-8")
        + SOURCE.encode("utf-8")[result.end_byte:]
    )
    assert result.original_fragment in result.replacement_fragment
    assert "auto* __restrict__" in result.replacement_fragment
    assert result.replacement_fragment.count("ISAC_CHECKED_ALIAS_FALLBACK_PATH") == 2
    assert "__SIZE_TYPE__" in result.replacement_fragment
    assert "__UINTPTR_TYPE__" in result.replacement_fragment


def test_model_cannot_omit_a_guarded_source_or_add_cpp():
    plan = discover_alias_plans(SOURCE)[0]
    with pytest.raises(PlanRejected) as omitted:
        apply_checked_plan(SOURCE, replace(plan, guarded_sources=("a",)))
    assert omitted.value.code == "incomplete_alias_guard"
    with pytest.raises(PlanRejected) as reordered:
        apply_checked_plan(SOURCE, replace(plan, guarded_sources=("b", "a")))
    assert reordered.value.code == "incomplete_alias_guard"
    payload = {
        "template_id": plan.template_id,
        "source_sha256": plan.source_sha256,
        "loop_offset": plan.loop_offset,
        "node_offset": plan.node_offset,
        "guarded_sources": list(plan.guarded_sources),
    }
    assert parse_transformation_plan(payload) == plan
    with pytest.raises(PlanRejected) as code_field:
        parse_transformation_plan({**payload, "cpp": "out[i] = 0;"})
    assert code_field.value.code == "plan_structure"


@pytest.mark.parametrize("source", [
    SOURCE.replace("a[i] + alpha", "a[i + 1] + alpha"),
    SOURCE.replace("a[i] + alpha", "a[i - 1] + alpha"),
    SOURCE.replace("out[i] =", "out[i] +="),
    SOURCE.replace("a[i] + alpha", "out[i - 1] + alpha"),
    SOURCE.replace("const double* a", "const volatile double* a"),
    SOURCE.replace("const double* a", "const float* a"),
    SOURCE.replace("i < n", "i < n - 1"),
    SOURCE.replace("out[i] = a[i]", "out[i] = helper(a[i])").replace(
        "// π", "double helper(double);\n// π"
    ),
    SOURCE.replace("out[i] = a[i] + alpha * b[i];", "out[i] = a[i]; out[i] += b[i];"),
    SOURCE.replace("    for (int i", "    out = &alpha;\n    for (int i"),
    SOURCE.replace("    }\n}", "    }\n    for (int j = 0; j < n; ++j) out[j] = a[j];\n}"),
])
def test_unsafe_or_unsupported_shapes_offer_no_alias_plan(source):
    assert discover_alias_plans(source) == ()


def test_stale_source_and_wrong_node_are_rejected():
    plan = discover_alias_plans(SOURCE)[0]
    with pytest.raises(PlanRejected) as stale:
        apply_checked_plan(SOURCE + "\n", plan)
    assert stale.value.code == "stale_source"
    with pytest.raises(PlanRejected) as wrong_node:
        apply_checked_plan(SOURCE, replace(plan, node_offset=plan.node_offset + 1))
    assert wrong_node.value.code == "ambiguous_node"


@pytest.mark.parametrize("compiler", ["g++", "clang++"])
def test_compiled_fast_and_fallback_paths_match_original(compiler, tmp_path: Path):
    executable = shutil.which(compiler)
    if executable is None:
        pytest.skip(f"{compiler} is unavailable")
    plan = discover_alias_plans(SOURCE)[0]
    original = SOURCE.replace("void axpy(", "void original(")
    candidate = apply_checked_plan(SOURCE, plan).code.replace("void axpy(", "void transformed(")
    candidate = candidate.replace(
        "/* ISAC_CHECKED_ALIAS_FAST_PATH */",
        "/* ISAC_CHECKED_ALIAS_FAST_PATH */ ++fast_hits;",
    ).replace(
        "/* ISAC_CHECKED_ALIAS_FALLBACK_PATH */",
        "/* ISAC_CHECKED_ALIAS_FALLBACK_PATH */ ++fallback_hits;",
    )
    harness = r"""
#include <vector>
#include <cstring>
#include <cstdio>
int main() {
    for (int n : {-2, 0, 1, 2, 17, 64}) {
        for (int mode = 0; mode < 6; ++mode) {
            std::vector<double> before(300), after(300);
            for (size_t k = 0; k < before.size(); ++k)
                before[k] = (k%7 == 0) ? -double(k+1) : double(k+1);
            after = before;
            int a = 0, b = 90, out = 180;
            if (mode == 1) out = a;
            if (mode == 2) out = b;
            if (mode == 3) out = a+1;
            if (mode == 4) out = b+1;
            if (mode == 5) out = a = b = 0;
            int old_fast = fast_hits, old_fallback = fallback_hits;
            original(before.data()+out, before.data()+a, before.data()+b, 0.25, n);
            transformed(after.data()+out, after.data()+a, after.data()+b, 0.25, n);
            if (std::memcmp(before.data(), after.data(), before.size()*sizeof(double))) {
                std::printf("mismatch n=%d mode=%d\n", n, mode);
                return 1;
            }
#if defined(__x86_64__)
            bool disjoint = n > 0 && (mode == 0 || (n == 1 && (mode == 3 || mode == 4)));
            if (disjoint && fast_hits != old_fast+1) return 2;
            if (!disjoint && fallback_hits != old_fallback+1) return 3;
#endif
        }
    }
    return 0;
}
"""
    source_file = tmp_path / "alias_probe.cpp"
    binary = tmp_path / "alias_probe"
    source_file.write_text(
        original + "\nint fast_hits = 0, fallback_hits = 0;\n" + candidate + harness,
        encoding="utf-8",
    )
    subprocess.run(
        [executable, "-std=c++17", "-O3", str(source_file), "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=10)
