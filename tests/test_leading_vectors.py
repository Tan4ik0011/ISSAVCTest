"""MVV must recognize the complete kernel and reject unsafe near matches."""
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from Backend.checked_transformations import PlanRejected
from Backend.checked_leading_vectors import (
    LEADING_VECTORS, analyze_leading_vectors, build_leading_vectors_candidate,
    discover_leading_vectors_plans, parse_leading_vectors_plan,
)
from Backend.leading_vectors_pipeline import run_leading_vectors
from Backend.leading_vectors_runner import run_leading_vectors_job
from Backend.benchmarker import BenchmarkEngine, BenchmarkPolicyError
from Backend.pattern_service import list_patterns

SOURCE = (Path(__file__).resolve().parents[1] / "examples/e41_leading_vectors.cpp").read_text()


def test_complete_kernel_is_discovered_and_deterministic():
    plan, = discover_leading_vectors_plans(SOURCE)
    assert plan.template_id == LEADING_VECTORS
    assert parse_leading_vectors_plan(asdict(plan)) == plan
    shape = analyze_leading_vectors(SOURCE)
    assert shape.parameter_order == ("matrix", "vector", "rows", "lda", "start", "n", "gamma")
    code = build_leading_vectors_candidate(SOURCE,plan)
    assert code == build_leading_vectors_candidate(SOURCE,plan)
    assert "_mm256_mul_pd" in code and "_mm256_add_pd" in code and "_mm256_sub_pd" in code
    assert "ISAC_MVV_PREPARE" in code and "ISAC_MVV_FALLBACK" in code
    assert "scalar += matrix[row * lda + i] * vector[i]" in code


@pytest.mark.parametrize("source", [
    SOURCE.replace("i < n", "i <= n"),
    SOURCE.replace("++i", "i += 2"),
    SOURCE.replace("scalar *= gamma", "scalar += gamma"),
    SOURCE.replace("-= scalar", "+= scalar"),
    SOURCE.replace("scalar = 0.0", "scalar = 1.0"),
    SOURCE.replace("const double* vector", "volatile const double* vector"),
    SOURCE.replace("double* matrix", "float* matrix"),
    SOURCE.replace("const double* vector", "double* vector"),
    SOURCE.replace("int row = 0", "int row = 1"),
    SOURCE.replace("scalar *= gamma;", "scalar *= gamma; matrix[0] = 0.0;"),
    SOURCE.replace("scalar *= gamma;", "scalar *= gamma; gamma = 1.0;"),
    SOURCE.replace("matrix[row * lda + i] -= scalar * vector[i]", "matrix[row * lda + i] -= scalar * vector[i+1]"),
    SOURCE.replace("for (int i = start; i < n; ++i)", "for (int i = start; i < lda; ++i)",1),
    "double state;\n" + SOURCE,
])
def test_near_matches_are_rejected(source):
    with pytest.raises(PlanRejected):
        discover_leading_vectors_plans(source)


def test_stale_source_bad_offsets_extra_fields_and_tampered_candidate_are_rejected():
    plan, = discover_leading_vectors_plans(SOURCE)
    with pytest.raises(PlanRejected, match="source changed"):
        build_leading_vectors_candidate(SOURCE+"\n",plan)
    with pytest.raises(PlanRejected, match="offsets"):
        build_leading_vectors_candidate(SOURCE,replace(plan,node_offset=plan.node_offset+1))
    with pytest.raises(PlanRejected):
        parse_leading_vectors_plan({**asdict(plan),"code":"arbitrary"})
    code = build_leading_vectors_candidate(SOURCE,plan)
    with pytest.raises(BenchmarkPolicyError, match="regenerated"):
        run_leading_vectors_job(BenchmarkEngine(),SOURCE,code+"\n",asdict(plan))


def test_generated_names_do_not_rewrite_parameter_names_or_fallback():
    source = SOURCE.replace("matrix","Pbegin").replace("vector","MVVORIGINAL").replace("scalar","MVVROLE0")
    plan, = discover_leading_vectors_plans(source)
    code = build_leading_vectors_candidate(source,plan)
    assert "auto* isac_rows_" in code and "=Pbegin+" in code
    assert "MVVROLE0 += Pbegin[row * lda + i] * MVVORIGINAL[i]" in code


def test_numeric_policy_requires_explicit_opt_in_and_no_unverified_candidate_is_returned():
    class Queue:
        def leading_vectors(self,*args,**kwargs):
            return {"success":False,"failure_stage":"sanitizer","error":"bad"}
    first = run_leading_vectors(SOURCE,Queue())
    assert first["status"] == "numeric_policy_required" and "candidate_code" not in first
    second = run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)
    assert second["status"] == "verification_failed" and "candidate_code" not in second


def test_verified_result_preserves_numeric_policy_and_source_identity():
    from tests.test_row_simd import portfolio
    class Queue:
        def leading_vectors(self,original,candidate,*,plan):
            assert candidate == build_leading_vectors_candidate(original,parse_leading_vectors_plan(plan))
            return portfolio(original)
    result = run_leading_vectors(SOURCE,Queue(),allow_numeric_tolerance=True)
    assert result["status"] == "verified" and result["correctness"] == "verified_with_tolerance"
    assert result["numeric_policy"]["relative_tolerance"] == 1e-10
    assert result["selected_variant"] == "N4"
    assert result["geometry"]["preparation_in_timing"] is False


def test_mvv_is_in_catalog_for_the_full_kernel():
    patterns = list_patterns(SOURCE)["patterns"]
    applicable = [p for p in patterns if p["applicable"]]
    assert [p["template_id"] for p in applicable] == [LEADING_VECTORS]
