from __future__ import annotations

import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

from Backend.llm_engine import VerificationStatus
from Backend.llm_eval import (
    _select_candidate,
    aggregate_eval_reports,
    corpus_fingerprint,
    load_eval_corpus,
    load_eval_manifest_contract,
    run_llm_eval,
)
from Backend.llm_metrics import (
    CompilerSpeedup,
    CompilerVectorizationRecord,
    LLMCandidateRecord,
    LLMRunRecord,
)
from Backend.models import AnalysisResult, SQLiteRepository


def _candidate(
    *,
    index: int,
    status: str,
    speedup: float | None = None,
    selected: bool = False,
) -> LLMCandidateRecord:
    return LLMCandidateRecord(
        candidate_index=index,
        repair_attempt=0,
        category="LIB01",
        level=4,
        generated=True,
        status=status,
        stage="benchmark" if status == "verified" else "compile",
        compilation_ok=status == "verified",
        measured_speedup=speedup,
        llm_time_ms=10.0,
        verifier_time_ms=20.0,
        benchmark_speedups=(
            (
                CompilerSpeedup(
                    "GCC -O3",
                    speedup,
                    sample_count=15,
                    speedup_cv=0.03,
                    speedup_ci_low=max(0.001, speedup - 0.05),
                    speedup_ci_high=speedup + 0.05,
                ),
            )
            if speedup is not None
            else ()
        ),
        selected=selected,
    )


def _run(
    run_id: str,
    loop_id: str,
    candidates: tuple[LLMCandidateRecord, ...],
    *,
    evidence_sufficient: bool = True,
    selected: int | None = None,
    speedup: float | None = None,
    reason: str | None = None,
    optimization_eligible: bool | None = None,
    eligibility_status: str | None = None,
    safety_expectation: str = "unknown",
    compiler_vectorization: tuple[CompilerVectorizationRecord, ...] = (),
) -> LLMRunRecord:
    eligible = (
        evidence_sufficient
        if optimization_eligible is None
        else optimization_eligible
    )
    return LLMRunRecord(
        run_id=run_id,
        loop_id=loop_id,
        provider="mock",
        model="mock-v1",
        prompt_version="prompt-v1",
        schema_version="schema-v1",
        levels=(4,),
        evidence_hash="a" * 64 if evidence_sufficient else "",
        evidence_sufficient=evidence_sufficient,
        candidate_count=sum(item.generated for item in candidates),
        llm_request_count=len(candidates),
        candidates=candidates,
        llm_time_ms=sum(item.llm_time_ms for item in candidates),
        verifier_time_ms=sum(item.verifier_time_ms for item in candidates),
        measured_speedup=speedup,
        selected_candidate_index=selected,
        selected_category="LIB01" if selected is not None else None,
        no_result_reason=reason,
        created_at="2026-09-19T00:00:00+00:00",
        optimization_eligible=eligible,
        eligibility_status=(
            eligibility_status
            or ("eligible" if eligible else "insufficient_evidence")
        ),
        safety_expectation=safety_expectation,
        outcome_status=(
            "selected_accelerating" if selected is not None
            else (reason or "unknown")
        ),
        compiler_vectorization=compiler_vectorization,
    )


def test_sqlite_stores_privacy_safe_llm_history(tmp_path) -> None:
    database = tmp_path / "history.db"
    candidate = _candidate(index=1, status="verified", speedup=1.4, selected=True)
    run = _run(
        "run-1", "kernel.cpp:4:1", (candidate,), selected=1, speedup=1.4,
        compiler_vectorization=(CompilerVectorizationRecord(
            compiler="GCC", compile_ok=True, status="not_vectorized",
            vectorized=False, reason_codes=("aliasing",),
        ),),
    )
    repository = SQLiteRepository(database)
    session = repository.save_session(
        AnalysisResult(analyzed_loop_count=1, llm_runs=[run]),
        session_id="analysis-1",
        source_file="kernel.cpp",
    )

    rows = repository.get_llm_runs(session.name)
    assert len(rows) == 1
    assert rows[0]["analysis_id"] == "analysis-1"
    assert rows[0]["loop_id"] == "kernel.cpp:4:1"
    assert rows[0]["prompt_version"] == "prompt-v1"
    assert rows[0]["schema_version"] == "schema-v1"
    assert rows[0]["levels"] == [4]
    assert rows[0]["candidate_count"] == 1
    assert rows[0]["check_statuses"][0]["status"] == "verified"
    benchmark = rows[0]["candidates"][0]["benchmark_speedups"][0]
    assert benchmark["sample_count"] == 15
    assert benchmark["speedup_cv"] == 0.03
    assert benchmark["speedup_ci_low"] == pytest.approx(1.35)
    assert benchmark["speedup_ci_high"] == pytest.approx(1.45)
    assert rows[0]["llm_time_ms"] == 10.0
    assert rows[0]["verifier_time_ms"] == 20.0
    assert rows[0]["selected_candidate_index"] == 1
    assert rows[0]["optimization_eligible"] is True
    assert rows[0]["eligibility_status"] == "eligible"
    assert rows[0]["safety_expectation"] == "unknown"
    assert rows[0]["outcome_status"] == "selected_accelerating"
    assert rows[0]["compiler_vectorization"] == [{
        "compiler": "GCC",
        "compile_ok": True,
        "status": "not_vectorized",
        "vectorized": False,
        "reason_codes": ["aliasing"],
    }]

    columns = {
        row[1]
        for row in sqlite3.connect(database).execute("PRAGMA table_info(llm_runs)")
    }
    assert {
        "analysis_id", "loop_id", "provider", "model", "prompt_version",
        "schema_version", "levels_json", "evidence_hash", "candidate_count",
        "check_statuses_json", "llm_time_ms", "verifier_time_ms",
        "measured_speedup", "selected_candidate_index", "no_result_reason",
        "optimization_eligible", "eligibility_status", "safety_expectation",
        "outcome_status", "compiler_vectorization_json",
    } <= columns


def test_existing_sqlite_is_migrated_with_legacy_defaults(tmp_path) -> None:
    database = tmp_path / "legacy.db"
    schema = SQLiteRepository._SCHEMA_SQL
    for declaration in (
        "        optimization_eligible    INTEGER NOT NULL DEFAULT 1,\n",
        "        eligibility_status       TEXT NOT NULL DEFAULT 'legacy_eligible',\n",
        "        safety_expectation       TEXT NOT NULL DEFAULT 'unknown',\n",
        "        outcome_status           TEXT NOT NULL DEFAULT 'unknown',\n",
        "        compiler_vectorization_json TEXT NOT NULL DEFAULT '[]',\n",
    ):
        schema = schema.replace(declaration, "")
    with sqlite3.connect(database) as con:
        con.executescript(schema)
        con.execute(
            """INSERT INTO analysis_sessions
               (id, source_file, source_hash, created_at, baseline, commit_sha,
                branch, issue_count, loop_count, result_json)
               VALUES ('legacy-analysis', '', '', '2026-01-01', 0, '', '', 0, 1, '{}')"""
        )
        con.execute(
            """INSERT INTO llm_runs
               (id, analysis_id, loop_id, provider, model, prompt_version,
                schema_version, levels_json, evidence_hash, evidence_sufficient,
                candidate_count, llm_request_count, check_statuses_json,
                candidates_json, llm_time_ms, verifier_time_ms,
                measured_speedup, selected_candidate_index, selected_category,
                no_result_reason, created_at)
               VALUES ('legacy-run', 'legacy-analysis', 'k.cpp:1:1', 'mock',
                       'mock-v1', 'p1', 's1', '[4]', '', 1, 0, 1, '[]', '[]',
                       1.0, 0.0, NULL, NULL, NULL, 'model_unsupported',
                       '2026-01-01')"""
        )

    rows = SQLiteRepository(database).get_llm_runs("legacy-analysis")

    assert len(rows) == 1
    assert rows[0]["optimization_eligible"] is True
    assert rows[0]["eligibility_status"] == "legacy_eligible"
    assert rows[0]["safety_expectation"] == "unknown"
    assert rows[0]["outcome_status"] == "unknown"


def test_llm_report_uses_loop_coverage_and_aggregates_rates(tmp_path) -> None:
    verified = _candidate(index=1, status="verified", speedup=1.44, selected=True)
    failed = _candidate(index=2, status="compile_failed")
    runs = [
        _run(
            "run-fast", "k.cpp:2:1", (verified, failed),
            selected=1, speedup=1.44,
        ),
        _run(
            "run-no-evidence", "k.cpp:8:1", (), evidence_sufficient=False,
            reason="insufficient_evidence",
        ),
    ]
    repository = SQLiteRepository(tmp_path / "metrics.db")
    repository.save_session(
        AnalysisResult(analyzed_loop_count=2, llm_runs=runs),
        session_id="analysis-metrics",
    )

    report = repository.get_llm_report("analysis-metrics")
    assert report["total_loops"] == 2
    assert report["processed_loops"] == 2
    assert report["eligible_loops"] == 1
    assert report["evidence_pack_rate"] == 0.5
    assert report["candidate_creation_rate"] == 1.0
    assert report["overall_candidate_rate"] == 0.5
    assert report["compile_rate"] == 0.5
    assert report["verified_rate"] == 0.5
    assert report["coverage"] == 1.0
    assert report["accelerated_loop_rate"] == 0.5
    assert report["end_to_end_yield"] == 0.5
    assert report["safety_accuracy"] is None
    assert report["median_speedup"] == 1.44
    assert report["geometric_mean_speedup"] == 1.44
    assert report["average_llm_requests_per_loop"] == 1.0
    compiler_group = report["speedup_by_compiler_and_level"][0]
    assert compiler_group["median_cv"] == 0.03
    assert compiler_group["median_ci_low"] == 1.39
    assert compiler_group["median_ci_high"] == 1.49
    assert compiler_group["min_sample_count"] == 15
    assert report["rejection_status_distribution"] == {"compile_failed": 1}
    assert report["no_result_reasons"] == {"insufficient_evidence": 1}
    assert "source" not in report["metric_definition"].lower()


def test_selection_requires_real_speedup_even_at_unit_threshold() -> None:
    def result(speedup: float) -> dict[str, object]:
        return {
            "success": True,
            "validation_passed": True,
            "results": [
                {
                    "config": compiler,
                    "valid": True,
                    "speedup": speedup,
                    "sample_count": 15,
                    "speedup_cv": 0.01,
                    "speedup_ci_low": speedup,
                    "speedup_ci_high": speedup + 0.01,
                }
                for compiler in ("GCC -O3", "Clang -O3")
            ],
        }

    suggestions = [
        SimpleNamespace(
            verification_status=VerificationStatus.VERIFIED,
            measured_speedup=1.0,
            benchmark_result=result(1.0),
        ),
        SimpleNamespace(
            verification_status=VerificationStatus.VERIFIED,
            measured_speedup=1.001,
            benchmark_result=result(1.001),
        ),
    ]

    assert _select_candidate(suggestions[:1], min_speedup=1.0) is None
    assert _select_candidate(suggestions, min_speedup=1.0) == 1


def test_llm_storage_never_persists_source_prompts_or_keys(tmp_path) -> None:
    database = tmp_path / "private.db"
    result = run_llm_eval(database, provider="mock")
    raw_database = database.read_bytes()

    assert result["metrics"]["total_loops"] == 36
    assert b"out[i] = 2.0f * in[i]" not in raw_database
    assert b"BEGIN_PROJECT_EVIDENCE_JSON" not in raw_database
    assert b"deterministic_mock_candidate" not in raw_database
    assert b"LLM_API_KEY" not in raw_database
    assert b"Authorization: Bearer" not in raw_database


def test_eval_corpus_covers_required_categories_and_is_stable() -> None:
    cases = load_eval_corpus()
    contract = load_eval_manifest_contract()
    categories = {case.category for case in cases}
    assert {
        "simple_array", "reduction", "stencil", "recurrence", "aliasing",
        "remainder", "masked_branching", "branching_unsafe",
        "indirect_access", "unsafe", "misalignment", "aos",
        "aos_unsafe", "loop_fusion", "fusion_unsafe",
        "constant_stride", "constant_stride_unsafe",
    } <= categories
    assert contract == {
        "schema_version": 2,
        "corpus_version": "issavct-simd-eval-2",
        "seed": 20260919,
        "execution_model": "single_thread_simd",
    }
    assert sum(case.expected_outcome == "generator_pending" for case in cases) == 0
    assert all(
        strategy.startswith("trusted.")
        for case in cases for strategy in case.allowed_strategies
    )
    assert corpus_fingerprint() == corpus_fingerprint()


def test_mock_eval_report_is_reproducible(tmp_path) -> None:
    first = run_llm_eval(tmp_path / "first.db", provider="mock")
    second = run_llm_eval(tmp_path / "second.db", provider="mock")

    assert first["corpus_hash"] == second["corpus_hash"]
    assert first["corpus_case_count"] == second["corpus_case_count"] == 36
    assert first["corpus_contract"]["execution_model"] == "single_thread_simd"
    assert first["selection_policy"]["freeform_generation"] is False
    assert first["selection_policy"]["repair_budget"] == 0
    assert first["metrics"] == second["metrics"]
    assert first["metrics"]["processed_loops"] == 36
    assert first["metrics"]["eligible_loops"] == 21
    assert first["metrics"]["coverage"] == pytest.approx(16 / 21, abs=1e-6)
    assert first["metrics"]["target_eligible_loops"] == 21
    assert first["metrics"]["target_simd_coverage"] == pytest.approx(16 / 21, abs=1e-6)
    assert first["metrics"]["end_to_end_yield"] == pytest.approx(16 / 36, abs=1e-6)
    assert first["metrics"]["candidate_creation_rate"] == 1.0
    assert first["metrics"]["safety_accuracy"] == 1.0
    assert first["metrics"]["fully_verified_candidate_count"] == 36
    assert first["metrics"]["verified_no_gain_candidate_count"] == 6
    assert first["metrics"]["alias_guarded_candidate_count"] == 16
    assert first["metrics"]["alias_guard_verified_candidate_count"] == 16
    assert first["metrics"]["masked_branch_candidate_count"] == 9
    assert first["metrics"]["masked_branch_verified_candidate_count"] == 9
    summaries = {item["strategy"]: item for item in first["metrics"]["strategy_summary"]}
    assert summaries["trusted.portable.masked_elementwise"]["verified_count"] == 2
    assert summaries["trusted.omp_simd.reduction_sum"]["verified_count"] == 1
    assert summaries["trusted.avx2.reduction_sum"]["verified_count"] == 2
    assert summaries["trusted.avx2.reverse_reduction"]["verified_count"] == 1
    assert summaries[
        "trusted.avx2.elementwise.alignment_guarded"
    ]["verified_count"] == 1
    assert summaries["trusted.avx2.loop_fusion"]["verified_count"] == 1
    assert summaries["trusted.avx2.aos_fields"]["verified_count"] == 2
    assert summaries["trusted.avx2.constant_stride"]["verified_count"] == 2
    assert first["metrics"]["outcome_status_distribution"] == {
        "policy_rejected": 10,
        "selected_accelerating": 16,
        "unsupported_pattern": 5,
        "verified_no_gain": 5,
    }

    rows = SQLiteRepository(tmp_path / "first.db").get_llm_runs()
    by_case = {
        str(row["loop_id"]).split("/")[1].split(".")[0]: row
        for row in rows
    }
    assert by_case["aliasing"]["no_result_reason"] is None
    alias_candidate = by_case["aliasing"]["candidates"][0]
    assert alias_candidate["alias_range_proof"] is True
    assert alias_candidate["alias_fast_path_verified"] is True
    assert alias_candidate["alias_fallback_path_verified"] is True
    branching_candidate = by_case["branching"]["candidates"][0]
    assert branching_candidate["masked_branching"] is True
    assert branching_candidate["masked_branch_verified"] is True
    # Both cases are recognized masked-branch shapes rejected by the safety
    # policy (speculative division / side effect), not unknown syntax.
    assert by_case["masked_branch_division"]["no_result_reason"] == "policy_rejected"
    assert by_case["masked_branch_side_effect"]["no_result_reason"] == "policy_rejected"
    assert by_case["recurrence"]["no_result_reason"] == "policy_rejected"
    assert by_case["remainder"]["no_result_reason"] == "verified_no_gain"
    assert by_case["remainder"]["candidates"][0]["status"] == "verified_no_gain"


def test_eval_can_select_one_case_for_the_first_runner_check(tmp_path) -> None:
    report = run_llm_eval(
        tmp_path / "one-case.db", provider="mock", case_ids=["simple_array"]
    )

    assert report["corpus_case_count"] == 1
    assert report["corpus_total_case_count"] == 36
    assert report["selection_policy"]["selected_cases"] == ["simple_array"]
    assert [item["case_id"] for item in report["cases"]] == ["simple_array"]


def test_eval_rejects_unknown_case_before_provider_or_runner(tmp_path) -> None:
    with pytest.raises(ValueError, match="Unknown eval case id"):
        run_llm_eval(
            tmp_path / "unknown.db", provider="mock", case_ids=["not-a-case"]
        )


def test_eval_accepts_only_single_or_three_pass_mode(tmp_path) -> None:
    with pytest.raises(ValueError, match="repetitions must be 1 or 3"):
        run_llm_eval(tmp_path / "invalid-repeat.db", provider="mock", repetitions=2)


def test_three_run_eval_uses_stable_two_of_three_policy(tmp_path) -> None:
    report = run_llm_eval(
        tmp_path / "repeated.db",
        provider="mock",
        case_ids=["simple_array", "constant_stride"],
        repetitions=3,
    )

    assert report["repetitions"] == 3
    assert report["stability_policy"]["required_selections"] == 2
    assert len(report["analysis_ids"]) == 3
    assert report["aggregate_metrics"] == {
        "total_unique_loops": 2,
        "target_eligible_loops": 2,
        "stable_selected_loop_count": 1,
        "stable_performance_coverage": 0.5,
        "stability_status_distribution": {
            "stable_selected": 1,
            "verified_no_gain": 1,
        },
    }
    cases = {item["case_id"]: item for item in report["cases"]}
    assert cases["simple_array"]["stability_status"] == "stable_selected"
    assert cases["simple_array"]["selected_runs"] == 3
    assert cases["constant_stride"]["stability_status"] == "verified_no_gain"
    assert len(SQLiteRepository(tmp_path / "repeated.db").get_llm_runs()) == 6


def test_aggregate_marks_one_of_three_as_unstable_gain() -> None:
    def report(outcome: str, selected: bool, analysis_id: str) -> dict[str, object]:
        return {
            "corpus_hash": "a" * 64,
            "corpus_contract": {"corpus_version": "test"},
            "implementation_hash": "b" * 64,
            "provider": "deterministic",
            "measurement_mode": "real_compilers",
            "analysis_id": analysis_id,
            "selection_policy": {"selected_cases": ["loop"]},
            "metrics": {},
            "cases": [{
                "case_id": "loop",
                "target_eligible": True,
                "outcome": outcome,
                "candidates": [{
                    "selected": selected,
                    "strategy": "trusted.avx2.elementwise.alias_guarded",
                    "benchmark_speedups": [{
                        "compiler": "GCC -O3", "speedup": 1.1,
                    }],
                }],
            }],
        }

    aggregate = aggregate_eval_reports([
        report("selected_accelerating", True, "run-1"),
        report("verified_no_gain", False, "run-2"),
        report("verified_no_gain", False, "run-3"),
    ])

    assert aggregate["aggregate_metrics"]["stable_selected_loop_count"] == 0
    assert aggregate["aggregate_metrics"]["stable_performance_coverage"] == 0.0
    assert aggregate["cases"][0]["stability_status"] == "unstable_gain"
    assert aggregate["cases"][0]["median_selected_speedup_by_compiler"] == {
        "GCC -O3": 1.1,
    }


def test_deterministic_eval_never_uses_manifest_speedup(tmp_path, monkeypatch):
    class Runner:
        calls = 0

        def run(self, original, candidate):
            self.calls += 1
            return {"success": True, "validation_passed": False,
                    "failure_stage": "correctness", "results": []}

    from Backend.llm_engine import LLMEngine
    runner = Runner()
    monkeypatch.setattr(LLMEngine, "_benchmark_client_from_env", staticmethod(lambda: runner))
    report = run_llm_eval(tmp_path / "real.db", provider="deterministic")
    assert runner.calls == 36
    assert report["measurement_mode"] == "real_compilers"
    assert report["metrics"]["coverage"] == 0
    assert report["metrics"]["eligible_loops"] == 21
    assert report["metrics"]["average_llm_requests_per_loop"] == 0


def test_deterministic_eval_requires_isolated_runner(tmp_path, monkeypatch):
    from Backend.llm_engine import LLMEngine
    monkeypatch.setattr(LLMEngine, "_benchmark_client_from_env", staticmethod(lambda: None))
    with pytest.raises(RuntimeError, match="isolated benchmark spool"):
        run_llm_eval(tmp_path / "real.db", provider="deterministic")


def test_candidate_marker_cannot_change_ground_truth_eligibility():
    from Backend.llm_eval import _evidence_for_case
    from Backend.llm_metrics import build_llm_run_record
    case = next(c for c in load_eval_corpus() if c.case_id == "unsafe_bounds")
    _, evidence = _evidence_for_case(case)
    suggestion = SimpleNamespace(suggested_code="/* ISSAVCT_MASKED_BRANCH_V1 */",
                                 strategy="none", verification_status="unsafe")
    record = build_llm_run_record(loop_id=evidence.loop_id, levels=(3,),
                                 evidence_pack=evidence, suggestions=[suggestion],
                                 selected_index=None, provider="mock", model="mock")
    assert not record.optimization_eligible
    assert record.safety_expectation == "reject"


def test_one_compiler_gain_is_not_selected_as_portable_gain():
    from Backend.llm_eval import _evidence_for_case
    from Backend.llm_metrics import build_llm_run_record

    case = next(c for c in load_eval_corpus() if c.case_id == "simple_array")
    _, evidence = _evidence_for_case(case)
    rows = [
        {
            "config": "GCC -O3", "valid": True, "speedup": 1.20,
            "sample_count": 31, "speedup_cv": 0.02,
            "speedup_ci_low": 1.15, "speedup_ci_high": 1.25,
            "adaptive_sampling_used": True,
            "initial_sample_count": 15,
            "adaptive_max_sample_count": 31,
            "adaptive_cv_trigger": 0.10,
            "adaptive_iteration_multiplier": 3,
        },
        {
            "config": "Clang -O3", "valid": True, "speedup": 0.98,
            "sample_count": 15, "speedup_cv": 0.02,
            "speedup_ci_low": 0.95, "speedup_ci_high": 1.01,
        },
    ]
    suggestion = SimpleNamespace(
        suggested_code="trusted-generated-translation-unit",
        candidate_generated=True,
        candidate_index=1,
        repair_attempt=0,
        category="LIB01",
        level=4,
        verification_status=VerificationStatus.VERIFIED,
        verification_stage="benchmark",
        compilation_ok=True,
        measured_speedup=1.20,
        benchmark_result={
            "success": True, "validation_passed": True, "results": rows,
        },
        strategy="trusted.portable.elementwise",
    )

    record = build_llm_run_record(
        loop_id=evidence.loop_id,
        levels=evidence.levels,
        evidence_pack=evidence,
        suggestions=[suggestion],
        selected_index=None,
        provider="mock",
        model="mock",
    )

    assert record.selected_candidate_index is None
    assert record.outcome_status == "compiler_specific_gain"
    assert record.candidates[0].status == "compiler_specific_gain"
    assert record.candidates[0].benchmark_decision == "compiler_specific_gain:GCC -O3"
    adaptive = record.candidates[0].benchmark_speedups[0]
    assert adaptive.sample_count == 31
    assert adaptive.adaptive_sampling_used is True
    assert adaptive.initial_sample_count == 15
    assert adaptive.adaptive_max_sample_count == 31
    assert adaptive.adaptive_cv_trigger == 0.10
    assert adaptive.adaptive_iteration_multiplier == 3


def test_run_record_sanitizes_compiler_vectorization_evidence():
    from Backend.llm_eval import _evidence_for_case
    from Backend.llm_metrics import build_llm_run_record
    case = next(c for c in load_eval_corpus() if c.case_id == "remainder")
    _, evidence = _evidence_for_case(case)
    evidence = replace(evidence, compiler_data={
        "compilers": [{
            "compiler": "Clang",
            "compile_ok": True,
            "status": "not_vectorized",
            "vectorized": False,
            "reasons": [{
                "code": "dependence",
                "detail": "secret source expression must not be persisted",
                "line": 4,
            }],
        }],
        "normalized_obstacles": ["dependence"],
    })

    record = build_llm_run_record(
        loop_id=evidence.loop_id,
        levels=(case.level,),
        evidence_pack=evidence,
        suggestions=[],
        selected_index=None,
        provider="mock",
        model="mock",
    )

    assert record.compiler_vectorization == (CompilerVectorizationRecord(
        compiler="Clang",
        compile_ok=True,
        status="not_vectorized",
        vectorized=False,
        reason_codes=("dependence",),
    ),)
    assert "secret source expression" not in repr(record)


def test_saved_report_rendering_is_reproducible(tmp_path):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).parents[1] / "eval" / "report_stage123.py"
    spec = importlib.util.spec_from_file_location("stage_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = run_llm_eval(tmp_path / "report.db", provider="mock")
    import json
    assert module.render([report]) == module.render([json.loads(json.dumps(report))])
    assert "synthetic" in module.render([report])
    assert "out[i]" not in module.render([report])
