"""The integer hoist must preserve the empty-loop and alias cases."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest

from Backend.checked_transformations import (
    INVARIANT_HOIST, PlanRejected, apply_checked_plan, discover_hoist_plans,
)


SOURCE = """void scale(int* out, const int* src, int x, int y, int n) {
    for (int i = 0; i < n; ++i) {
        out[i] = src[i] * (x * y);
    }
}
"""


def test_hoist_is_guarded_and_changes_only_one_ast_expression():
    plans = discover_hoist_plans(SOURCE)
    assert len(plans) == 1
    plan = plans[0]
    assert plan.template_id == INVARIANT_HOIST
    result = apply_checked_plan(SOURCE, plan)
    assert result == apply_checked_plan(SOURCE, plan)
    assert result.code.encode("utf-8") == (
        SOURCE.encode("utf-8")[:result.start_byte]
        + result.replacement_fragment.encode("utf-8")
        + SOURCE.encode("utf-8")[result.end_byte:]
    )
    assert "if (n > 0)" in result.replacement_fragment
    assert "const auto isac_invariant_" in result.replacement_fragment
    assert result.original_fragment in result.replacement_fragment


@pytest.mark.parametrize("source", [
    SOURCE.replace("(x * y)", "(i * y)"),
    SOURCE.replace("(x * y)", "(src[i] * y)"),
    SOURCE.replace("int x, int y", "double x, double y"),
    SOURCE.replace("int x, int y", "volatile int x, int y"),
    SOURCE.replace("(x * y)", "(x / y)"),
    SOURCE.replace("(x * y)", "(helper(x) * y)").replace(
        "void scale", "int helper(int);\nvoid scale"
    ),
    SOURCE.replace("    for (int i", "    out = &x;\n    for (int i"),
    SOURCE.replace("out[i] = src[i] * (x * y);", "out[i] = src[i] * (x * y); ++x;"),
])
def test_unproved_invariance_offers_no_plan(source):
    assert discover_hoist_plans(source) == ()


def test_stale_or_wrong_expression_is_rejected():
    plan = discover_hoist_plans(SOURCE)[0]
    with pytest.raises(PlanRejected) as stale:
        apply_checked_plan(SOURCE + "\n", plan)
    assert stale.value.code == "stale_source"
    with pytest.raises(PlanRejected) as missing:
        apply_checked_plan(SOURCE, replace(plan, node_offset=plan.node_offset + 1))
    assert missing.value.code == "ambiguous_node"


@pytest.mark.parametrize("compiler", ["g++", "clang++"])
def test_compiled_hoist_matches_original(compiler, tmp_path: Path):
    executable = shutil.which(compiler)
    if executable is None:
        pytest.skip(f"{compiler} is unavailable")
    plan = discover_hoist_plans(SOURCE)[0]
    original = SOURCE.replace("void scale(", "void original(")
    candidate = apply_checked_plan(SOURCE, plan).code.replace("void scale(", "void transformed(")
    harness = r"""
#include <vector>
#include <cstring>
int main() {
    for (int n : {-2, 0, 1, 2, 17, 64}) {
        for (int mode = 0; mode < 3; ++mode) {
            std::vector<int> before(160), after(160);
            for (size_t k = 0; k < before.size(); ++k) before[k] = int(k%11)-5;
            after = before;
            int src = 0, out = mode == 0 ? 80 : mode == 1 ? 0 : 1;
            int x = n <= 0 ? 2147483647 : 1;
            int y = n <= 0 ? 2147483647 : -1;
            original(before.data()+out, before.data()+src, x, y, n);
            transformed(after.data()+out, after.data()+src, x, y, n);
            if (std::memcmp(before.data(), after.data(), before.size()*sizeof(int))) return 1;
        }
    }
    return 0;
}
"""
    source_file = tmp_path / "hoist_probe.cpp"
    binary = tmp_path / "hoist_probe"
    source_file.write_text(original + candidate + harness, encoding="utf-8")
    subprocess.run(
        [executable, "-std=c++17", "-O3", str(source_file), "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=10)
