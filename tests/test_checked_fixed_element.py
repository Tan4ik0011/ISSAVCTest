"""The fixed-element split must preserve the loop's state transition."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest

from Backend.checked_compiler_feedback import _candidate_loop_lines
from Backend.checked_transformations import (
    PlanRejected, SPLIT_FIXED_ELEMENT, apply_checked_plan,
    discover_fixed_element_plans, parse_transformation_plan,
)
from Backend.fixed_element_pipeline import run_fixed_element


SOURCE = """void fixed_element(float* a, const float* b, int n) {
    for (int i = 0; i < n; ++i) {
        a[i] = a[n/2] + b[i];
    }
}
"""


def test_split_is_deterministic_and_targets_two_fast_loops():
    plans = discover_fixed_element_plans(SOURCE)
    assert len(plans) == 1
    plan = plans[0]
    assert plan.template_id == SPLIT_FIXED_ELEMENT
    assert parse_transformation_plan({
        "template_id": plan.template_id,
        "source_sha256": plan.source_sha256,
        "loop_offset": plan.loop_offset,
        "node_offset": plan.node_offset,
    }) == plan
    applied = apply_checked_plan(SOURCE, plan)
    assert applied == apply_checked_plan(SOURCE, plan)
    assert "ISAC_FIXED_FAST_PATH" in applied.code
    assert "ISAC_FIXED_FALLBACK" in applied.code
    assert "reinterpret_cast" not in applied.code
    assert "__UINTPTR_TYPE__" not in applied.code
    assert "a + n <= b || b + n <= a" in applied.code
    assert applied.code.count("for (int i = 0; i < n; ++i)") == 1
    first, last = _candidate_loop_lines(SOURCE, plan)
    assert first < last
    assert "ISAC_FIXED_SUFFIX" in "\n".join(applied.code.splitlines()[first-2:last])
    with pytest.raises(PlanRejected, match="fixed-element read"):
        apply_checked_plan(SOURCE, replace(plan, node_offset=plan.node_offset + 1))


@pytest.mark.parametrize("source", [
    SOURCE.replace("a[n/2]", "a[i-1]"),
    SOURCE.replace("+ b[i]", "+ b[i+1]"),
    SOURCE.replace("a[i] =", "a[i] +="),
    SOURCE.replace("a[n/2] + b[i]", "a[n/2] + b[i] + 1"),
    SOURCE.replace("a[n/2]", "a[next()]"),
    SOURCE.replace("float* a", "volatile float* a"),
    SOURCE.replace("a[i] = a[n/2] + b[i];", "a[i] = a[n/2] + b[i]; a[0] = 0;"),
])
def test_unsupported_shapes_offer_no_plan(source):
    if "next()" in source:
        source = "int next();\n" + source
    assert discover_fixed_element_plans(source) == ()


def test_fixed_index_constant_and_reject_parameter_until_matrix_covers_it():
    assert len(discover_fixed_element_plans(SOURCE.replace("a[n/2]", "a[0]"))) == 1
    assert discover_fixed_element_plans(SOURCE.replace("a[n/2]", "a[4294967296]")) == ()
    parameter = SOURCE.replace("int n)", "int n, int k)").replace("a[n/2]", "a[k]")
    assert discover_fixed_element_plans(parameter) == ()


def test_pipeline_does_not_return_unverified_code():
    class Queue:
        def compiler_report(self, source):
            return {"success": True, "compiler_feedback": {
                "toolchains": {"GCC": "test", "Clang": "test"},
                "reports": [
                    {"compiler": name, "compile_ok": True, "remarks": [
                        {"line": 2, "kind": "not_vectorized", "message": "missed"},
                    ]} for name in ("GCC", "Clang")
                ],
            }}

        def run(self, original, candidate, *, verification_matrix=None, checked_plan=None):
            assert checked_plan["template_id"] == SPLIT_FIXED_ELEMENT
            assert "guarded_sources" not in checked_plan
            assert candidate == apply_checked_plan(
                original, discover_fixed_element_plans(original)[0],
            ).code
            return {"success": False, "failure_stage": "correctness", "error": "mismatch"}

    result = run_fixed_element(SOURCE, Queue())
    assert result["status"] != "verified"
    assert "candidate_code" not in result


def test_pipeline_returns_separate_correctness_vectorization_and_speed():
    class Queue:
        def compiler_report(self, source):
            return {"success": True, "compiler_feedback": {
                "toolchains": {"GCC": "test", "Clang": "test"},
                "reports": [{"compiler": name, "compile_ok": True, "remarks": [
                    {"line": 2, "kind": "not_vectorized", "message": "missed"},
                ]} for name in ("GCC", "Clang")],
            }}

        def run(self, original, candidate, *, verification_matrix=None, checked_plan=None):
            assert verification_matrix["floating_point_policy"] == "exact"
            assert candidate == apply_checked_plan(
                original, discover_fixed_element_plans(original)[0],
            ).code
            return {"success": True, "validation_passed": True,
                    "verification_matrix": {"verified": True},
                    "results": [{"config": "GCC", "valid": True, "speedup": 1.2,
                                 "speedup_ci_low": 1.1, "speedup_ci_high": 1.3}],
                    "compiler_feedback": {"comparison": [
                        {"compiler": "GCC", "baseline": {"status": "not_vectorized"},
                         "candidate": {"status": "vectorized"}, "newly_vectorized": True},
                    ]}}

    result = run_fixed_element(SOURCE, Queue())
    assert result["status"] == "verified"
    assert result["correctness"] == "verified"
    assert result["vectorization"][0]["newly_vectorized"] is True
    assert result["performance"][0]["speedup_ci_low"] == 1.1
    assert result["polly"]["status"] == "not_run"
    assert result["candidate_code"] != SOURCE


@pytest.mark.parametrize("compiler", ["g++", "clang++"])
def test_compiled_split_matches_original_with_overlap(compiler, tmp_path: Path):
    binary = shutil.which(compiler)
    if binary is None:
        pytest.skip(f"{compiler} is unavailable")
    plan = discover_fixed_element_plans(SOURCE)[0]
    original = SOURCE.replace("void fixed_element(", "void original(")
    candidate = apply_checked_plan(SOURCE, plan).code.replace(
        "void fixed_element(", "void transformed(",
    )
    harness = r"""
#include <cstring>
#include <cstdio>
#include <vector>
int main() {
    for (int n : {0, 1, 2, 3, 15, 16, 17, 63, 64, 65}) {
        for (int mode = 0; mode < 4; ++mode) {
            std::vector<float> a(3*n+32), b(3*n+32);
            for (size_t j = 0; j < a.size(); ++j)
                a[j] = b[j] = float(int(j*17%101)-50) / 8.0f;
            int a_at = n+4;
            int b_at = mode == 0 ? 0 : mode == 1 ? a_at :
                       mode == 2 ? a_at+1 : a_at-1;
            b = a;
            original(a.data()+a_at, a.data()+b_at, n);
            transformed(b.data()+a_at, b.data()+b_at, n);
            if (std::memcmp(a.data(), b.data(), a.size()*sizeof(float))) {
                std::printf("mismatch n=%d mode=%d\n", n, mode);
                return 1;
            }
        }
    }
    return 0;
}
"""
    source = tmp_path / "fixed_probe.cpp"
    target = tmp_path / "fixed_probe"
    source.write_text(original + candidate + harness, encoding="utf-8")
    subprocess.run([binary, "-O3", "-std=c++17", str(source), "-o", str(target)],
                   check=True, capture_output=True, text=True, timeout=30)
    subprocess.run([str(target)], check=True, capture_output=True, text=True, timeout=10)
