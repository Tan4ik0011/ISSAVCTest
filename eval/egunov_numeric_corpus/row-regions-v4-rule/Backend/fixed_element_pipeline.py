"""Deterministic end-to-end service for one fixed-element loop template."""

from __future__ import annotations

from dataclasses import asdict

import clang.cindex as clang

from .benchmark_queue import BenchmarkQueueClient, BenchmarkQueueError
from .candidate_verifier import CandidateVerifier
from .checked_compiler_feedback import offered_loop_feedback
from .checked_fixed_element import discover_fixed_element_plans, _shape
from .checked_transformations import (
    PlanRejected, _parse, _same_file, _walk, apply_checked_plan,
)


def _no_plan_reason(source: str) -> tuple[str, str]:
    try:
        unit = _parse(source, "input.cpp")
        loops = [node for node in _walk(unit.cursor)
                 if node.kind == clang.CursorKind.FOR_STMT and _same_file(node, "input.cpp")]
        if not loops:
            return "no_loop", "No for loop was found"
        try:
            _shape(source.encode("utf-8"), unit.cursor, loops[0], "input.cpp")
        except PlanRejected as exc:
            return exc.code, str(exc)
        return "no_safe_plan", "No supported fixed-element plan was found"
    except PlanRejected as exc:
        return exc.code, str(exc)


def run_fixed_element(
    source: str, client: BenchmarkQueueClient, *, loop_offset: int | None = None,
    force: bool = False,
) -> dict[str, object]:
    """Discover, compile, check and measure without asking an LLM to write code."""
    try:
        plans = discover_fixed_element_plans(source)
    except PlanRejected as exc:
        return {"status": "unsupported_source", "reason_code": exc.code, "reason": str(exc)}
    if loop_offset is not None:
        plans = tuple(plan for plan in plans if plan.loop_offset == loop_offset)
    if not plans:
        code, reason = _no_plan_reason(source)
        return {"status": "no_safe_plan", "reason_code": code, "reason": reason}
    if len(plans) != 1:
        return {"status": "ambiguous_loop", "reason_code": "select_loop",
                "reason": "Select one loop_offset", "offered_plans": [asdict(p) for p in plans]}
    plan = plans[0]
    try:
        report_job = client.compiler_report(source)
    except (BenchmarkQueueError, OSError) as exc:
        return {"status": "compiler_feedback_unavailable", "reason": str(exc)}
    feedback = report_job.get("compiler_feedback")
    reports = feedback.get("reports") if isinstance(feedback, dict) else None
    if (report_job.get("success") is not True or not isinstance(reports, list)
            or {r.get("compiler") for r in reports if isinstance(r, dict)} != {"GCC", "Clang"}
            or any(not isinstance(r, dict) or r.get("compile_ok") is not True for r in reports)):
        return {"status": "compiler_feedback_unavailable", "compiler_feedback": feedback}
    try:
        baseline = offered_loop_feedback(source, (plan,), feedback)[0]
        applied = apply_checked_plan(source, plan)
    except (PlanRejected, ValueError) as exc:
        return {"status": "plan_rejected", "reason_code": getattr(exc, "code", "feedback"),
                "reason": str(exc)}
    if not force and all(item["status"] == "vectorized" for item in baseline["compilers"]):
        return {"status": "already_vectorized", "plan": asdict(plan),
                "baseline": baseline, "compiler_feedback": feedback}
    verification = CandidateVerifier(client).verify(
        source, applied.code, checked_plan=plan,
    )
    if verification.status != "verified":
        return {"status": verification.status, "reason_code": verification.stage,
                "reason": verification.detail, "plan": asdict(plan),
                "baseline": baseline, "verification": verification.benchmark_result}
    benchmark = verification.benchmark_result or {}
    candidate_feedback = benchmark.get("compiler_feedback")
    vectorization = (candidate_feedback.get("comparison")
                     if isinstance(candidate_feedback, dict) else None)
    performance = [
        {"compiler": row.get("config"), "original_us": row.get("original"),
         "candidate_us": row.get("optimized"), "speedup": row.get("speedup"),
         "speedup_ci_low": row.get("speedup_ci_low"),
         "speedup_ci_high": row.get("speedup_ci_high"),
         "valid": row.get("valid")}
        for row in benchmark.get("results", []) if isinstance(row, dict)
    ]
    return {
        "status": "verified", "plan": asdict(plan),
        "candidate_code": applied.code,
        "changed_bytes": {"start": applied.start_byte, "end": applied.end_byte},
        "original_fragment": applied.original_fragment,
        "replacement_fragment": applied.replacement_fragment,
        "correctness": "verified", "baseline": baseline,
        "vectorization": vectorization or "unavailable",
        "performance": performance,
        "polly": benchmark.get("polly", {"status": "not_run"}),
        "toolchain": feedback.get("toolchains", {}),
        "benchmark": benchmark,
    }
