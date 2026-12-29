"""Selection cannot turn model text into executable source or bypass runner proof."""

import json
from dataclasses import asdict

import pytest

from Backend.benchmarker import (
    BenchmarkEngine, BenchmarkPolicyError, _instrument_alias_guard,
    validate_benchmark_source,
)
from Backend.checked_pipeline import CheckedPipeline
from Backend.checked_transformations import apply_checked_plan, discover_alias_plans


SOURCE = """void axpy(double* out, const double* a, const double* b, double alpha, int n) {
    for (int i = 0; i < n; ++i) { out[i] = a[i] + alpha * b[i]; }
}
"""


class FakeModel:
    enabled = True

    def __init__(self, answers):
        self.answers = iter(answers)
        self.prompts = []

    def _call_llm(self, prompt, system_prompt="", *, response_schema=None):
        self.prompts.append((prompt, system_prompt, response_schema))
        return json.dumps(next(self.answers))


class FakeQueue:
    def __init__(self):
        self.calls = []

    def compiler_report(self, source):
        return {"success": True, "compiler_feedback": {
            "toolchains": {"GCC": "test", "Clang": "test"},
            "reports": [
                {"compiler": name, "compile_ok": True, "remarks": []}
                for name in ("GCC", "Clang")
            ],
        }}

    def run(self, original, candidate, *, verification_matrix=None, checked_plan=None):
        self.calls.append((original, candidate, verification_matrix, checked_plan))
        return {
            "success": True, "validation_passed": True,
            "verification_matrix": {"verified": True}, "results": [],
        }


def _answer(plan):
    return {
        "status": "selected", "template_id": plan.template_id,
        "loop_offset": plan.loop_offset, "node_offset": plan.node_offset,
        "guarded_sources": list(plan.guarded_sources), "reason": "alias evidence",
    }


def test_model_selects_offered_plan_and_queue_receives_exact_plan():
    plan = discover_alias_plans(SOURCE)[0]
    queue = FakeQueue()
    model = FakeModel([_answer(plan)])
    result = CheckedPipeline(model, queue).run(SOURCE)
    assert result["status"] == "verified"
    assert result["correctness"] == "verified"
    assert result["vectorization"] == "unavailable"
    original, candidate, matrix, transmitted = queue.calls[0]
    assert original == SOURCE
    assert candidate == apply_checked_plan(SOURCE, plan).code
    assert transmitted == asdict(plan)
    assert matrix["floating_point_policy"] == "exact"
    prompt = json.loads(model.prompts[0][0])
    assert prompt["compiler_feedback"][0]["compilers"][0]["compiler"] == "GCC"


def test_no_compiler_reports_prevents_model_selection():
    class NoReports(FakeQueue):
        def compiler_report(self, source):
            return {"success": False, "error": "compiler unavailable"}

    model = FakeModel([])
    result = CheckedPipeline(model, NoReports()).run(SOURCE)
    assert result["status"] == "compiler_feedback_unavailable"
    assert not model.prompts


def test_two_positive_compiler_remarks_skip_model_and_transformation():
    class AlreadyVectorized(FakeQueue):
        def compiler_report(self, source):
            return {"success": True, "compiler_feedback": {
                "toolchains": {"GCC": "test", "Clang": "test"},
                "reports": [
                    {"compiler": name, "compile_ok": True, "remarks": [
                        {"line": 2, "kind": "vectorized", "message": "loop vectorized"},
                    ]}
                    for name in ("GCC", "Clang")
                ],
            }}

    queue = AlreadyVectorized()
    model = FakeModel([])
    result = CheckedPipeline(model, queue).run(SOURCE)
    assert result["status"] == "already_vectorized"
    assert result["accepted_plan"] is None
    assert not model.prompts
    assert not queue.calls


def test_model_cpp_field_is_rejected_and_no_candidate_is_run():
    plan = discover_alias_plans(SOURCE)[0]
    queue = FakeQueue()
    result = CheckedPipeline(FakeModel([{**_answer(plan), "cpp": "out[0] = 0;"}]), queue).run(
        SOURCE, max_attempts=1,
    )
    assert result["status"] == "no_verified_plan"
    assert result["attempts"][0]["code"] == "model_schema"
    assert not queue.calls


def test_model_may_retry_after_unoffered_plan():
    plan = discover_alias_plans(SOURCE)[0]
    wrong = {**_answer(plan), "guarded_sources": ["a"]}
    queue = FakeQueue()
    model = FakeModel([wrong, _answer(plan)])
    result = CheckedPipeline(model, queue).run(SOURCE)
    assert result["status"] == "verified"
    assert result["attempts"][0]["code"] == "unoffered_plan"
    assert len(model.prompts) == 2
    assert len(queue.calls) == 1


def test_runner_contract_rejects_changed_candidate_before_compilation():
    plan = discover_alias_plans(SOURCE)[0]
    candidate = apply_checked_plan(SOURCE, plan).code
    with pytest.raises(BenchmarkPolicyError, match="differs from the checked plan"):
        BenchmarkEngine().run(SOURCE, candidate + "\n", checked_plan=plan)


def test_checked_alias_directives_and_counters_require_plan():
    plan = discover_alias_plans(SOURCE)[0]
    candidate = apply_checked_plan(SOURCE, plan).code
    with pytest.raises(BenchmarkPolicyError):
        validate_benchmark_source(candidate)
    validate_benchmark_source(candidate, checked_alias=True)
    with pytest.raises(BenchmarkPolicyError, match="requires a validated plan"):
        _instrument_alias_guard(candidate)
    instrumented, required = _instrument_alias_guard(candidate, checked_alias=True)
    assert required
    assert instrumented.count("++__issavct_alias_fast_path_hits") == 1
    assert instrumented.count("++__issavct_alias_fallback_path_hits") == 2
