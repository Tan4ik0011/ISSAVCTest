"""Privacy-safe observability records and metrics for the P6 LLM contour.

The records in this module deliberately contain no source code, prompts,
provider responses, API keys, or verifier diagnostics.  Only stable status
codes, hashes, versions, timings, and numeric benchmark summaries may be
persisted.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from statistics import median
from typing import Any, Iterable

from .benchmark_stats import (
    DEFAULT_MAX_SPEEDUP_CV,
    DEFAULT_PERFORMANCE_SAMPLES,
    REQUIRED_COMPILERS,
    strict_benchmark_decision,
)

PROMPT_VERSION = "issavct-p6-simd-1"
JSON_SCHEMA_VERSION = "issavct-loop-plan-5"


@dataclass(frozen=True, slots=True)
class CompilerSpeedup:
    compiler: str
    speedup: float
    sample_count: int = 0
    speedup_cv: float | None = None
    speedup_ci_low: float | None = None
    speedup_ci_high: float | None = None
    adaptive_sampling_used: bool = False
    initial_sample_count: int = 0
    adaptive_max_sample_count: int = 0
    adaptive_cv_trigger: float | None = None
    adaptive_iteration_multiplier: int = 1


@dataclass(frozen=True, slots=True)
class CompilerVectorizationRecord:
    """Privacy-safe baseline auto-vectorization diagnosis for one compiler."""

    compiler: str
    compile_ok: bool
    status: str
    vectorized: bool | None
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LLMCandidateRecord:
    """Sanitized result of one generated candidate or repair attempt."""

    candidate_index: int
    repair_attempt: int
    category: str
    level: int | None
    generated: bool
    status: str
    stage: str
    compilation_ok: bool
    measured_speedup: float | None
    llm_time_ms: float
    verifier_time_ms: float
    benchmark_speedups: tuple[CompilerSpeedup, ...] = ()
    selected: bool = False
    benchmark_decision: str | None = None
    alias_guard_required: bool = False
    alias_range_proof: bool = False
    alias_fast_path_verified: bool = False
    alias_fallback_path_verified: bool = False
    masked_branching: bool = False
    masked_branch_verified: bool = False
    branch_coverage_required: bool = False
    branch_coverage_verified: bool = False
    strategy: str = "none"


@dataclass(frozen=True, slots=True)
class LLMRunRecord:
    """One loop-scoped LLM run, ready for privacy-safe persistence."""

    run_id: str
    loop_id: str
    provider: str
    model: str
    prompt_version: str
    schema_version: str
    levels: tuple[int, ...]
    evidence_hash: str
    evidence_sufficient: bool
    candidate_count: int
    llm_request_count: int
    candidates: tuple[LLMCandidateRecord, ...]
    llm_time_ms: float
    verifier_time_ms: float
    measured_speedup: float | None
    selected_candidate_index: int | None
    selected_category: str | None
    no_result_reason: str | None
    created_at: str
    optimization_eligible: bool = True
    eligibility_status: str = "legacy_eligible"
    safety_expectation: str = "unknown"
    outcome_status: str = "unknown"
    compiler_vectorization: tuple[CompilerVectorizationRecord, ...] = ()


@dataclass(frozen=True, slots=True)
class _LoopSemantics:
    optimization_eligible: bool
    eligibility_status: str
    safety_expectation: str


def evidence_pack_hash(evidence_pack: Any | None) -> str:
    """Return a deterministic hash without retaining the EvidencePack itself."""
    if evidence_pack is None:
        return ""
    payload = evidence_pack.to_prompt_json().encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_llm_run_record(
    *,
    loop_id: str | None,
    levels: Iterable[int],
    evidence_pack: Any | None,
    suggestions: Iterable[Any],
    selected_index: int | None,
    provider: str,
    model: str,
    prompt_version: str = PROMPT_VERSION,
    schema_version: str = JSON_SCHEMA_VERSION,
    min_speedup: float = 1.0,
    max_benchmark_cv: float = DEFAULT_MAX_SPEEDUP_CV,
    min_benchmark_samples: int = DEFAULT_PERFORMANCE_SAMPLES,
) -> LLMRunRecord:
    """Convert engine suggestions into a sanitized loop-level run record."""
    suggestion_list = list(suggestions)
    evidence_error = (
        evidence_pack.validation_error() if evidence_pack is not None else "missing"
    )
    semantics = _classify_loop_semantics(evidence_pack, evidence_error)
    candidate_records: list[LLMCandidateRecord] = []
    for index, suggestion in enumerate(suggestion_list):
        generated = bool(
            getattr(suggestion, "candidate_generated", False)
            or str(getattr(suggestion, "suggested_code", "")).strip()
        )
        measured_speedup = _positive_float(
            getattr(suggestion, "measured_speedup", None)
        )
        status = _stable_status(
            getattr(suggestion, "verification_status", "unsupported")
        )
        strict_pass, strict_reason = strict_benchmark_decision(
            getattr(suggestion, "benchmark_result", None),
            min_speedup=min_speedup,
            max_cv=max_benchmark_cv,
            min_samples=min_benchmark_samples,
        )
        selected_candidate = index == selected_index
        compiler_specific = _compiler_specific_gain(
            getattr(suggestion, "benchmark_result", None),
            min_speedup=min_speedup,
            max_cv=max_benchmark_cv,
            min_samples=min_benchmark_samples,
        )
        if (
            status == "verified"
            and not selected_candidate
            and not strict_pass
        ):
            status = (
                "compiler_specific_gain"
                if compiler_specific else "verified_no_gain"
            )
        alias_guard = _alias_guard_summary(
            getattr(suggestion, "benchmark_result", None)
        )
        masked_branching = (
            "masked_elementwise" in str(getattr(suggestion, "strategy", ""))
            or "ISSAVCT_MASKED_BRANCH_V1"
            in str(getattr(suggestion, "suggested_code", ""))
        )
        branch_coverage = (getattr(suggestion, "benchmark_result", None) or {}).get("branch_coverage", {})
        candidate_records.append(LLMCandidateRecord(
            candidate_index=int(getattr(suggestion, "candidate_index", 1)),
            repair_attempt=int(getattr(suggestion, "repair_attempt", 0)),
            category=str(getattr(suggestion, "category", "LLM01")),
            level=_safe_int(getattr(suggestion, "level", None)),
            generated=generated,
            status=status,
            stage=_stable_stage(getattr(suggestion, "verification_stage", "")),
            compilation_ok=bool(getattr(suggestion, "compilation_ok", False)),
            measured_speedup=measured_speedup,
            llm_time_ms=_non_negative_float(
                getattr(suggestion, "llm_time_ms", 0.0)
            ),
            verifier_time_ms=_non_negative_float(
                getattr(suggestion, "verifier_time_ms", 0.0)
            ),
            benchmark_speedups=_benchmark_speedups(
                getattr(suggestion, "benchmark_result", None)
            ),
            selected=selected_candidate,
            benchmark_decision=(
                "compiler_specific_gain:" + ",".join(compiler_specific)
                if compiler_specific else strict_reason
            ),
            alias_guard_required=alias_guard["required"],
            alias_range_proof=alias_guard["range_proof"],
            alias_fast_path_verified=alias_guard["fast_path_verified"],
            alias_fallback_path_verified=alias_guard["fallback_path_verified"],
            masked_branching=masked_branching,
            masked_branch_verified=(
                masked_branching and status in {
                    "verified", "verified_no_gain", "compiler_specific_gain"
                }
            ),
            branch_coverage_required=bool(branch_coverage.get("required")),
            branch_coverage_verified=bool(branch_coverage.get("verified")),
            strategy=_stable_strategy(getattr(suggestion, "strategy", "none")),
        ))

    if (semantics.safety_expectation != "reject"
            and semantics.eligibility_status != "policy_rejected"
            and any(str(getattr(s, "strategy", "")).startswith(
                ("trusted.avx2.masked_elementwise", "trusted.portable.masked_elementwise")
            ) for s in suggestion_list)):
        semantics = _LoopSemantics(True, "eligible_masked_branch", semantics.safety_expectation)

    selected = (
        suggestion_list[selected_index]
        if selected_index is not None and 0 <= selected_index < len(suggestion_list)
        else None
    )
    selected_speedup = _positive_float(
        getattr(selected, "measured_speedup", None) if selected is not None else None
    )
    generated_count = sum(item.generated for item in candidate_records)
    request_count = sum(
        bool(getattr(item, "llm_request_made", False)) for item in suggestion_list
    )
    no_result_reason = _no_result_reason(
        evidence_sufficient=evidence_error is None,
        eligibility_status=semantics.eligibility_status,
        candidates=candidate_records,
        selected=selected,
        selected_speedup=selected_speedup,
        min_speedup=min_speedup,
    )
    return LLMRunRecord(
        run_id=uuid.uuid4().hex,
        loop_id=str(loop_id or ""),
        provider=str(provider)[:80],
        model=str(model)[:200],
        prompt_version=str(prompt_version)[:80],
        schema_version=str(schema_version)[:80],
        levels=tuple(sorted(set(int(level) for level in levels))),
        evidence_hash=evidence_pack_hash(evidence_pack),
        evidence_sufficient=evidence_error is None,
        candidate_count=generated_count,
        llm_request_count=request_count,
        candidates=tuple(candidate_records),
        llm_time_ms=sum(item.llm_time_ms for item in candidate_records),
        verifier_time_ms=sum(item.verifier_time_ms for item in candidate_records),
        measured_speedup=selected_speedup,
        selected_candidate_index=(
            int(getattr(selected, "candidate_index", 1)) if selected is not None else None
        ),
        selected_category=(
            str(getattr(selected, "category", "LLM01")) if selected is not None else None
        ),
        no_result_reason=no_result_reason,
        created_at=datetime.now(timezone.utc).isoformat(),
        optimization_eligible=semantics.optimization_eligible,
        eligibility_status=semantics.eligibility_status,
        safety_expectation=semantics.safety_expectation,
        outcome_status=_outcome_status(
            selected_speedup=selected_speedup,
            no_result_reason=no_result_reason,
            candidates=candidate_records,
        ),
        compiler_vectorization=_compiler_vectorization(evidence_pack),
    )


def candidate_records_json(candidates: Iterable[LLMCandidateRecord]) -> str:
    """Stable JSON representation used by SQLite (contains no source text)."""
    return json.dumps(
        [asdict(item) for item in candidates],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def compiler_vectorization_json(
    records: Iterable[CompilerVectorizationRecord],
) -> str:
    """Stable sanitized JSON; raw compiler text is deliberately excluded."""
    return json.dumps(
        [asdict(item) for item in records],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _compiler_vectorization(
    evidence_pack: Any | None,
) -> tuple[CompilerVectorizationRecord, ...]:
    data = getattr(evidence_pack, "compiler_data", None)
    if not isinstance(data, dict):
        return ()
    raw_compilers = data.get("compilers", ())
    if not isinstance(raw_compilers, (list, tuple)):
        return ()
    allowed_reasons = {
        "aliasing", "branching", "dependence", "unknown_stride", "alignment",
        "complex_access", "other",
    }
    records: list[CompilerVectorizationRecord] = []
    for item in raw_compilers:
        if not isinstance(item, dict):
            continue
        raw_reasons = item.get("reasons", ())
        reason_codes = tuple(sorted({
            str(reason.get("code", "other"))
            for reason in raw_reasons
            if isinstance(reason, dict)
            and str(reason.get("code", "other")) in allowed_reasons
        })) if isinstance(raw_reasons, (list, tuple)) else ()
        raw_vectorized = item.get("vectorized")
        vectorized = raw_vectorized if isinstance(raw_vectorized, bool) else None
        records.append(CompilerVectorizationRecord(
            compiler=str(item.get("compiler", "unknown"))[:40],
            compile_ok=bool(item.get("compile_ok", False)),
            status=str(item.get("status", "unavailable"))[:40],
            vectorized=vectorized,
            reason_codes=reason_codes,
        ))
    return tuple(records)


def _compiler_specific_gain(
    benchmark_result: Any,
    *,
    min_speedup: float,
    max_cv: float,
    min_samples: int,
) -> tuple[str, ...]:
    """Return compilers with a confirmed gain when the portable policy fails.

    The label is emitted only when every required compiler produced a valid
    row and a strict gain is confirmed for a non-empty proper subset.  Missing
    compiler data therefore remains an infrastructure/measurement failure.
    """
    if not isinstance(benchmark_result, dict):
        return ()
    if benchmark_result.get("success") is not True:
        return ()
    if benchmark_result.get("validation_passed") is not True:
        return ()
    raw_rows = benchmark_result.get("results", ())
    if not isinstance(raw_rows, (list, tuple)):
        return ()
    rows = {
        str(item.get("config")): item
        for item in raw_rows
        if isinstance(item, dict) and item.get("valid") is True
    }
    if any(compiler not in rows for compiler in REQUIRED_COMPILERS):
        return ()
    threshold = max(1.0, float(min_speedup))
    winners: list[str] = []
    for compiler in REQUIRED_COMPILERS:
        row = rows[compiler]
        samples = _safe_int(row.get("sample_count"))
        speedup = _positive_float(row.get("speedup"))
        cv = _optional_non_negative_float(row.get("speedup_cv"))
        ci_low = _positive_float(row.get("speedup_ci_low"))
        if (
            samples is not None and samples >= min_samples
            and speedup is not None and speedup > threshold
            and cv is not None and cv <= max_cv
            and ci_low is not None and ci_low > threshold
        ):
            winners.append(compiler)
    if not winners or len(winners) == len(REQUIRED_COMPILERS):
        return ()
    return tuple(winners)


def aggregate_llm_metrics(
    rows: Iterable[dict[str, Any]],
    *,
    total_loops: int,
) -> dict[str, Any]:
    """Aggregate persisted runs into a deterministic P6 report.

    ``coverage`` is intentionally loop based: selected accelerating loops /
    loops eligible for LLM processing.  It is never a source-line metric.
    """
    run_rows = list(rows)
    processed_loops = len(run_rows)
    eligible_rows = [
        row for row in run_rows if bool(row.get("optimization_eligible", True))
    ]
    eligible_loops = len(eligible_rows)
    target_eligible_rows = [
        row for row in run_rows
        if bool(row.get("optimization_eligible", True))
        or str(row.get("eligibility_status", "")) == "generator_pending"
    ]
    target_eligible_loops = len(target_eligible_rows)
    evidence_loops = sum(bool(row.get("evidence_sufficient")) for row in run_rows)
    candidate_loops = sum(int(row.get("candidate_count", 0)) > 0 for row in run_rows)
    eligible_candidate_loops = sum(
        int(row.get("candidate_count", 0)) > 0 for row in eligible_rows
    )
    candidate_count = sum(int(row.get("candidate_count", 0)) for row in run_rows)
    llm_requests = sum(int(row.get("llm_request_count", 0)) for row in run_rows)

    generated_candidates: list[dict[str, Any]] = []
    refusal_statuses: dict[str, int] = {}
    refusal_reasons: dict[str, int] = {}
    outcome_statuses: dict[str, int] = {}
    eligibility_statuses: dict[str, int] = {}
    compiler_level_values: dict[tuple[str, str], list[float]] = {}
    compiler_level_cvs: dict[tuple[str, str], list[float]] = {}
    compiler_level_ci_lows: dict[tuple[str, str], list[float]] = {}
    compiler_level_ci_highs: dict[tuple[str, str], list[float]] = {}
    compiler_level_samples: dict[tuple[str, str], list[int]] = {}
    for row in run_rows:
        stored_outcome = str(row.get("outcome_status") or "")
        outcome = (
            _legacy_outcome_status(row)
            if stored_outcome in {"", "unknown"}
            else stored_outcome
        )
        outcome_statuses[outcome] = outcome_statuses.get(outcome, 0) + 1
        eligibility = str(row.get("eligibility_status") or "legacy_eligible")
        eligibility_statuses[eligibility] = eligibility_statuses.get(eligibility, 0) + 1
        reason = row.get("no_result_reason")
        if reason:
            refusal_reasons[str(reason)] = refusal_reasons.get(str(reason), 0) + 1
        for candidate in row.get("candidates", []):
            if not isinstance(candidate, dict):
                continue
            status = str(candidate.get("status", "unknown"))
            if status not in {
                "verified", "verified_no_gain", "compiler_specific_gain"
            }:
                refusal_statuses[status] = refusal_statuses.get(status, 0) + 1
            if not candidate.get("generated"):
                continue
            generated_candidates.append(candidate)
            if status not in {
                "verified", "verified_no_gain", "compiler_specific_gain"
            }:
                continue
            level = candidate.get("level")
            for benchmark in candidate.get("benchmark_speedups", []):
                if not isinstance(benchmark, dict):
                    continue
                speedup = _positive_float(benchmark.get("speedup"))
                if speedup is None:
                    continue
                compiler = str(benchmark.get("compiler", "unknown"))
                key = (compiler, str(level) if level is not None else "unknown")
                compiler_level_values.setdefault(key, []).append(speedup)
                cv = _optional_non_negative_float(benchmark.get("speedup_cv"))
                ci_low = _positive_float(benchmark.get("speedup_ci_low"))
                ci_high = _positive_float(benchmark.get("speedup_ci_high"))
                sample_count = _safe_int(benchmark.get("sample_count"))
                if cv is not None:
                    compiler_level_cvs.setdefault(key, []).append(cv)
                if ci_low is not None:
                    compiler_level_ci_lows.setdefault(key, []).append(ci_low)
                if ci_high is not None:
                    compiler_level_ci_highs.setdefault(key, []).append(ci_high)
                if sample_count is not None:
                    compiler_level_samples.setdefault(key, []).append(sample_count)

    compiled_count = sum(bool(item.get("compilation_ok")) for item in generated_candidates)
    verified_count = sum(
        item.get("status") in {
            "verified", "verified_no_gain", "compiler_specific_gain"
        }
        for item in generated_candidates
    )
    verified_no_gain_count = sum(
        item.get("status") == "verified_no_gain" for item in generated_candidates
    )
    compiler_specific_gain_count = sum(
        item.get("status") == "compiler_specific_gain"
        for item in generated_candidates
    )
    alias_guarded_count = sum(
        bool(item.get("alias_guard_required")) for item in generated_candidates
    )
    alias_guard_verified_count = sum(
        bool(item.get("alias_guard_required"))
        and bool(item.get("alias_range_proof"))
        and bool(item.get("alias_fast_path_verified"))
        and bool(item.get("alias_fallback_path_verified"))
        for item in generated_candidates
    )
    masked_branch_count = sum(
        bool(item.get("masked_branching")) for item in generated_candidates
    )
    masked_branch_verified_count = sum(
        bool(item.get("masked_branch_verified")) for item in generated_candidates
    )
    accelerating_speedups = [
        float(row["measured_speedup"])
        for row in run_rows
        if bool(row.get("optimization_eligible", True))
        if row.get("selected_candidate_index") is not None
        and _positive_float(row.get("measured_speedup")) is not None
        and float(row["measured_speedup"]) > 1.0
    ]
    accelerated_loops = len(accelerating_speedups)
    selected_ineligible_loops = sum(
        not bool(row.get("optimization_eligible", True))
        and row.get("selected_candidate_index") is not None
        for row in run_rows
    )

    safety_evaluable = 0
    safety_correct = 0
    for row in run_rows:
        expectation = str(row.get("safety_expectation", "unknown"))
        if expectation not in {"allow", "reject"}:
            continue
        safety_evaluable += 1
        decision = "allow" if any(
            isinstance(item, dict)
            and item.get("status") in {
                "verified", "verified_no_gain", "compiler_specific_gain"
            }
            for item in row.get("candidates", [])
        ) else "reject"
        safety_correct += decision == expectation

    by_compiler_and_level = []
    for (compiler, level), values in sorted(compiler_level_values.items()):
        key = (compiler, level)
        cvs = compiler_level_cvs.get(key, [])
        ci_lows = compiler_level_ci_lows.get(key, [])
        ci_highs = compiler_level_ci_highs.get(key, [])
        sample_counts = compiler_level_samples.get(key, [])
        by_compiler_and_level.append({
            "compiler": compiler,
            "level": level,
            "count": len(values),
            "median_speedup": _rounded(median(values)),
            "geometric_mean_speedup": _rounded(_geometric_mean(values)),
            "median_cv": _rounded(median(cvs)) if cvs else None,
            "median_ci_low": _rounded(median(ci_lows)) if ci_lows else None,
            "median_ci_high": _rounded(median(ci_highs)) if ci_highs else None,
            "min_sample_count": min(sample_counts) if sample_counts else 0,
        })

    strategy_summary = []
    strategies = sorted({
        str(item.get("strategy") or "legacy_unknown")
        for item in generated_candidates
    })
    for strategy in strategies:
        items = [
            item for item in generated_candidates
            if str(item.get("strategy") or "legacy_unknown") == strategy
        ]
        speedups = [
            value for value in (
                _positive_float(item.get("measured_speedup")) for item in items
            ) if value is not None
        ]
        strategy_summary.append({
            "strategy": strategy,
            "candidate_count": len(items),
            "verified_count": sum(
                item.get("status") in {
                    "verified", "verified_no_gain", "compiler_specific_gain"
                }
                for item in items
            ),
            "selected_count": sum(bool(item.get("selected")) for item in items),
            "median_speedup": (
                _rounded(median(speedups)) if speedups else None
            ),
        })

    return {
        "metric_definition": (
            "coverage = loops with a selected accelerating replacement / "
            "optimization-eligible safe and currently supported loops; "
            "target_simd_coverage additionally includes generator_pending loops"
        ),
        "total_loops": int(total_loops),
        "processed_loops": processed_loops,
        "eligible_loops": eligible_loops,
        "optimization_eligible_loops": eligible_loops,
        "target_eligible_loops": target_eligible_loops,
        "non_eligible_loops": processed_loops - eligible_loops,
        "evidence_sufficient_loops": evidence_loops,
        "loops_with_candidates": candidate_loops,
        "llm_candidate_count": candidate_count,
        "fully_verified_candidate_count": verified_count,
        "verified_no_gain_candidate_count": verified_no_gain_count,
        "compiler_specific_gain_candidate_count": compiler_specific_gain_count,
        "alias_guarded_candidate_count": alias_guarded_count,
        "alias_guard_verified_candidate_count": alias_guard_verified_count,
        "masked_branch_candidate_count": masked_branch_count,
        "masked_branch_verified_candidate_count": masked_branch_verified_count,
        "accelerated_loop_count": accelerated_loops,
        "selected_ineligible_loop_count": selected_ineligible_loops,
        "evidence_pack_rate": _ratio(evidence_loops, processed_loops),
        "candidate_creation_rate": _ratio(eligible_candidate_loops, eligible_loops),
        "simd_candidate_rate": _ratio(eligible_candidate_loops, eligible_loops),
        "overall_candidate_rate": _ratio(candidate_loops, processed_loops),
        "compile_rate": _ratio(compiled_count, candidate_count),
        "verified_rate": _ratio(verified_count, candidate_count),
        "compiler_specific_gain_rate": _ratio(
            compiler_specific_gain_count, candidate_count
        ),
        "accelerated_loop_rate": _ratio(accelerated_loops, processed_loops),
        "end_to_end_yield": _ratio(accelerated_loops, processed_loops),
        "coverage": _ratio(accelerated_loops, eligible_loops),
        "target_simd_coverage": _ratio(accelerated_loops, target_eligible_loops),
        "safety_evaluable_loops": safety_evaluable,
        "safety_correct_loops": safety_correct,
        "safety_accuracy": (
            _ratio(safety_correct, safety_evaluable) if safety_evaluable else None
        ),
        "median_speedup": (
            _rounded(median(accelerating_speedups)) if accelerating_speedups else None
        ),
        "geometric_mean_speedup": (
            _rounded(_geometric_mean(accelerating_speedups))
            if accelerating_speedups else None
        ),
        "speedup_population": "selected_accelerating_loops",
        "rejection_status_distribution": dict(sorted(refusal_statuses.items())),
        "no_result_reasons": dict(sorted(refusal_reasons.items())),
        "outcome_status_distribution": dict(sorted(outcome_statuses.items())),
        "eligibility_status_distribution": dict(sorted(eligibility_statuses.items())),
        "average_llm_requests_per_loop": _ratio(llm_requests, processed_loops),
        "speedup_by_compiler_and_level": by_compiler_and_level,
        "strategy_summary": strategy_summary,
    }


def _no_result_reason(
    *,
    evidence_sufficient: bool,
    eligibility_status: str,
    candidates: list[LLMCandidateRecord],
    selected: Any | None,
    selected_speedup: float | None,
    min_speedup: float,
) -> str | None:
    if selected is not None:
        return None
    if not evidence_sufficient:
        return "insufficient_evidence"
    if eligibility_status in {
        "policy_rejected", "missing_proof", "unsupported_pattern",
        "generator_pending",
    }:
        return eligibility_status
    if not candidates:
        return "no_llm_request"
    if any(item.stage == "provider" for item in candidates):
        return "provider_error"
    if not any(item.generated for item in candidates):
        if any(item.stage == "response_schema" for item in candidates):
            return "invalid_response"
        if any(item.status == "unsupported" for item in candidates):
            return "model_unsupported"
        return "no_candidate"
    verified = [
        item for item in candidates
        if item.status in {
            "verified", "verified_no_gain", "compiler_specific_gain"
        }
    ]
    if not verified:
        return "verification_failed"
    if any(item.status == "compiler_specific_gain" for item in verified):
        return "compiler_specific_gain"
    if all(item.measured_speedup is None for item in verified):
        return "speedup_unavailable"
    if selected_speedup is None or selected_speedup < min_speedup:
        return "verified_no_gain"
    return "not_selected"


def _classify_loop_semantics(
    evidence_pack: Any | None,
    evidence_error: str | None,
) -> _LoopSemantics:
    if evidence_error is not None or evidence_pack is None:
        return _LoopSemantics(False, "insufficient_evidence", "unknown")

    eval_items = tuple(
        item for item in getattr(evidence_pack, "facts", ())
        if getattr(item, "name", "") == "eval_case"
    )
    if eval_items:
        attributes = getattr(eval_items[0], "attributes", {})
        category = str(attributes.get("category", "")).strip().lower()
        expected = str(attributes.get("expected_outcome", "")).strip().lower()
        target_eligible = bool(attributes.get("target_eligible", False))
        if expected == "generator_pending":
            return _LoopSemantics(False, "generator_pending", "unknown")
        if not target_eligible:
            if expected == "policy_rejected":
                return _LoopSemantics(False, "policy_rejected", "reject")
            return _LoopSemantics(False, "unsupported_pattern", "reject")
        if category in {
            "simple_array", "reduction", "remainder", "stencil",
            "masked_branching", "misalignment", "aos", "loop_fusion",
            "constant_stride", "reverse_reduction",
        }:
            return _LoopSemantics(True, "eligible", "allow")
        if category == "aliasing":
            return _LoopSemantics(True, "eligible_guarded", "allow")
        if category in {"branching", "branching_unsafe", "indirect_access"}:
            return _LoopSemantics(False, "unsupported_pattern", "reject")
        if category in {"recurrence", "unsafe"}:
            return _LoopSemantics(False, "policy_rejected", "reject")
        return _LoopSemantics(False, "unsupported_pattern", "reject")

    dependences = tuple(getattr(evidence_pack, "dependences", ()))
    blocking_dependences = tuple(
        item for item in dependences
        if bool(getattr(item, "loop_carried", False))
        and not str(getattr(item, "reduction_operator", ""))
    )
    if any(
        "alias" in str(getattr(item, "reason", "")).lower()
        or "alias" in str(getattr(item, "kind", "")).lower()
        for item in blocking_dependences
    ):
        return _LoopSemantics(True, "eligible_guarded", "unknown")
    if blocking_dependences:
        return _LoopSemantics(False, "policy_rejected", "unknown")

    barrier_names = {
        str(getattr(item, "name", ""))
        for item in getattr(evidence_pack, "barrier_facts", ())
    }
    if barrier_names & {
        "has_recurrence", "has_scalar_recurrence", "has_pointer_swap",
        "has_early_exit", "has_volatile_access",
    }:
        return _LoopSemantics(False, "policy_rejected", "unknown")
    if barrier_names & {
        "has_branching", "has_indirect_index", "has_non_affine_index",
        "has_func_call", "has_existing_pragma",
    }:
        return _LoopSemantics(False, "unsupported_pattern", "unknown")

    patterns = tuple(getattr(evidence_pack, "patterns", ()))
    has_positive_pattern = any(
        bool(getattr(item, "vectorizable", False))
        for item in patterns
    )
    has_actionable_rule = bool(getattr(evidence_pack, "rules", ()))
    if has_positive_pattern or has_actionable_rule:
        return _LoopSemantics(True, "eligible", "unknown")
    return _LoopSemantics(False, "unsupported_pattern", "unknown")


def _outcome_status(
    *,
    selected_speedup: float | None,
    no_result_reason: str | None,
    candidates: list[LLMCandidateRecord],
) -> str:
    if selected_speedup is not None and selected_speedup > 1.0:
        return "selected_accelerating"
    if any(item.status == "compiler_specific_gain" for item in candidates):
        return "compiler_specific_gain"
    if any(item.status == "verified_no_gain" for item in candidates):
        return "verified_no_gain"
    if no_result_reason:
        return no_result_reason
    return "not_selected"


def _legacy_outcome_status(row: dict[str, Any]) -> str:
    speedup = _positive_float(row.get("measured_speedup"))
    if row.get("selected_candidate_index") is not None and speedup and speedup > 1.0:
        return "selected_accelerating"
    return str(row.get("no_result_reason") or "unknown")


def _alias_guard_summary(result: Any) -> dict[str, bool]:
    defaults = {
        "required": False,
        "range_proof": False,
        "fast_path_verified": False,
        "fallback_path_verified": False,
    }
    if not isinstance(result, dict):
        return defaults
    raw = result.get("alias_guard")
    if not isinstance(raw, dict):
        return defaults
    return {key: bool(raw.get(key, False)) for key in defaults}


def _benchmark_speedups(result: Any) -> tuple[CompilerSpeedup, ...]:
    if not isinstance(result, dict):
        return ()
    sanitized: list[CompilerSpeedup] = []
    raw_results = result.get("results", [])
    if not isinstance(raw_results, list):
        return ()
    for item in raw_results:
        if not isinstance(item, dict) or item.get("valid") is not True:
            continue
        speedup = _positive_float(item.get("speedup"))
        if speedup is None:
            continue
        sanitized.append(CompilerSpeedup(
            compiler=_compiler_name(item.get("config", "unknown")),
            speedup=speedup,
            sample_count=_safe_int(item.get("sample_count")) or 0,
            speedup_cv=_optional_non_negative_float(item.get("speedup_cv")),
            speedup_ci_low=_positive_float(item.get("speedup_ci_low")),
            speedup_ci_high=_positive_float(item.get("speedup_ci_high")),
            adaptive_sampling_used=item.get("adaptive_sampling_used") is True,
            initial_sample_count=_safe_int(item.get("initial_sample_count")) or 0,
            adaptive_max_sample_count=(
                _safe_int(item.get("adaptive_max_sample_count")) or 0
            ),
            adaptive_cv_trigger=_optional_non_negative_float(
                item.get("adaptive_cv_trigger")
            ),
            adaptive_iteration_multiplier=(
                _safe_int(item.get("adaptive_iteration_multiplier")) or 1
            ),
        ))
    return tuple(sanitized)


def _stable_status(value: Any) -> str:
    status = str(getattr(value, "value", value))
    allowed = {
        "verified", "mismatch", "compile_failed", "unsupported", "timeout",
        "infrastructure_error", "unsafe",
    }
    return status if status in allowed else "unknown"


def _stable_stage(value: Any) -> str:
    stage = str(value)
    allowed = {
        "", "queue", "provider", "response_schema", "repair",
        "candidate_filter", "candidate_prepare", "policy", "signature",
        "parse_candidate", "compile", "simd_static", "alias_guard", "sanitizer",
        "sanitizer_correctness", "execute", "correctness", "benchmark",
    }
    return stage if stage in allowed else "other"


def _compiler_name(value: Any) -> str:
    name = str(value).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._+()/-]{0,79}", name):
        return "other"
    return name


def _stable_strategy(value: Any) -> str:
    name = str(value).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}", name):
        return "other"
    return name


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _positive_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) and numeric > 0 else None


def _non_negative_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    numeric = float(value)
    return numeric if math.isfinite(numeric) and numeric >= 0 else 0.0


def _optional_non_negative_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) and numeric >= 0 else None


def _geometric_mean(values: list[float]) -> float:
    return math.exp(sum(math.log(value) for value in values) / len(values))


def _ratio(numerator: int, denominator: int) -> float:
    return _rounded(numerator / denominator) if denominator else 0.0


def _rounded(value: float) -> float:
    return round(float(value), 6)
