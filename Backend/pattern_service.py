"""Catalog and deterministic execution of the checked transformation templates."""

from __future__ import annotations

from dataclasses import asdict

from .benchmark_queue import BenchmarkQueueClient, BenchmarkQueueError
from .candidate_verifier import CandidateVerifier
from .checked_compiler_feedback import offered_loop_feedback
from .checked_transformations import (
    REGISTERED_TEMPLATES, SPLIT_FIXED_ELEMENT, PlanRejected,
    apply_checked_plan, discover_checked_plans,
)
from .fixed_element_pipeline import run_fixed_element
from .checked_leading_vectors import LEADING_VECTORS, LEADING_VECTORS_FLOAT, discover_leading_vectors_plans
from .leading_vectors_pipeline import run_leading_vectors


PATTERN_NAMES = {
    LEADING_VECTORS: "SIMD строк: N1/N4/МВВ",
    LEADING_VECTORS_FLOAT: "SIMD строк float: N1/N4/МВВ",
    "split_fixed_element.v1": "Чтение фиксированного элемента",
    "alias_versioning.v1": "Проверка перекрытия указателей",
    "branch_to_conditional.v1": "Ветвление в присваивании",
    "invariant_hoist.v1": "Вынос инвариантного выражения",
}

PATTERN_DESCRIPTIONS = {
    LEADING_VECTORS: "double/AVX2: скалярное произведение и обновление строк; выбор N1/N4/МВВ по проверкам и полному времени. Без подтверждённого выигрыша сохраняется исходник; atol=1e-12, rtol=1e-10.",
    LEADING_VECTORS_FLOAT: "float/AVX2, W=8: выбор N1/N4/МВВ по полному времени; atol=1e-6, rtol=1e-5. Без подтверждённого выигрыша сохраняется исходник.",
    "split_fixed_element.v1": "Разделение цикла в точке, где меняется читаемое значение.",
    "alias_versioning.v1": "Проверка пересечения массивов с сохранением исходного цикла.",
    "branch_to_conditional.v1": "Преобразование чистой ветки в условное присваивание.",
    "invariant_hoist.v1": "Вычисление неизменного выражения один раз перед циклом.",
}


def list_patterns(source: str) -> dict[str, object]:
    status = "ok"
    reason = None
    try:
        plans = discover_checked_plans(source)
    except PlanRejected as exc:
        plans = ()
        status = "unsupported_source"
        reason = str(exc)
    try:
        leading_plans = discover_leading_vectors_plans(source)
    except PlanRejected:
        leading_plans = ()
    return {
        "status": status,
        **({"reason": reason} if reason else {}),
        "patterns": [
            *[{"template_id": template, "name": PATTERN_NAMES[template],
             "description": PATTERN_DESCRIPTIONS[template],
             "applicable": any(p.template_id==template for p in leading_plans),
             "plan_count": sum(p.template_id==template for p in leading_plans),
             "numeric_policy": policy} for template,policy in ((LEADING_VECTORS,"mvv_tolerance"),(LEADING_VECTORS_FLOAT,"float_tolerance"))],
            *[
            {"template_id": spec.template_id,
             "name": PATTERN_NAMES.get(spec.template_id, spec.template_id),
             "description": PATTERN_DESCRIPTIONS.get(spec.template_id, spec.description),
             "applicable": any(plan.template_id == spec.template_id for plan in plans),
             "plan_count": sum(plan.template_id == spec.template_id for plan in plans)}
            for spec in REGISTERED_TEMPLATES
        ]],
    }


def run_pattern(
    source: str, client: BenchmarkQueueClient, *, template_id: str,
    loop_offset: int | None = None, force: bool = False, floating_point_policy: str = "exact",scalar_bindings=None,
) -> dict[str, object]:
    if template_id in {LEADING_VECTORS,LEADING_VECTORS_FLOAT}:
        return run_leading_vectors(source, client, loop_offset=loop_offset,
                                  allow_numeric_tolerance=floating_point_policy in {"mvv_tolerance","float_tolerance"},
                                  numeric_policy_name=floating_point_policy, template_id=template_id,scalar_bindings=scalar_bindings)
    if template_id == SPLIT_FIXED_ELEMENT:
        return run_fixed_element(source, client, loop_offset=loop_offset, force=force)
    if template_id not in {item.template_id for item in REGISTERED_TEMPLATES}:
        return {"status": "unknown_template", "reason_code": "unknown_template"}
    try:
        plans = tuple(plan for plan in discover_checked_plans(source)
                      if plan.template_id == template_id
                      and (loop_offset is None or plan.loop_offset == loop_offset))
    except PlanRejected as exc:
        return {"status": "unsupported_source", "reason_code": exc.code,
                "reason": str(exc)}
    if not plans:
        return {"status": "no_safe_plan", "reason_code": "not_applicable",
                "reason": "The selected template does not apply to this source"}
    if len(plans) != 1:
        return {"status": "ambiguous_loop", "reason_code": "select_loop",
                "reason": "Select one loop_offset",
                "offered_plans": [asdict(plan) for plan in plans]}
    plan = plans[0]
    try:
        report_job = client.compiler_report(source)
    except (BenchmarkQueueError, OSError) as exc:
        return {"status": "compiler_feedback_unavailable", "reason": str(exc)}
    feedback = report_job.get("compiler_feedback")
    reports = feedback.get("reports") if isinstance(feedback, dict) else None
    if (
        report_job.get("success") is not True or not isinstance(reports, list)
        or {row.get("compiler") for row in reports if isinstance(row, dict)} != {"GCC", "Clang"}
        or any(not isinstance(row, dict) or row.get("compile_ok") is not True
               for row in reports)
    ):
        return {"status": "compiler_feedback_unavailable", "compiler_feedback": feedback}
    try:
        baseline = offered_loop_feedback(source, (plan,), feedback)[0]
        applied = apply_checked_plan(source, plan)
    except (PlanRejected, ValueError) as exc:
        return {"status": "plan_rejected", "reason_code": getattr(exc, "code", "feedback"),
                "reason": str(exc)}
    if not force and all(row["status"] == "vectorized" for row in baseline["compilers"]):
        return {"status": "already_vectorized", "plan": asdict(plan), "baseline": baseline}
    verification = CandidateVerifier(client).verify(source, applied.code, checked_plan=plan)
    if verification.status != "verified":
        return {"status": verification.status, "reason_code": verification.stage,
                "reason": verification.detail, "plan": asdict(plan),
                "verification": verification.benchmark_result}
    benchmark = verification.benchmark_result or {}
    compiler_feedback = benchmark.get("compiler_feedback")
    return {
        "status": "verified", "plan": asdict(plan),
        "candidate_code": applied.code, "correctness": "verified",
        "vectorization": (compiler_feedback.get("comparison")
                          if isinstance(compiler_feedback, dict) else "unavailable"),
        "performance": [
            {"compiler": row.get("config"), "original_us": row.get("original"),
             "candidate_us": row.get("optimized"), "speedup": row.get("speedup"),
             "speedup_ci_low": row.get("speedup_ci_low"),
             "speedup_ci_high": row.get("speedup_ci_high"),
             "valid": row.get("valid")}
            for row in benchmark.get("results", []) if isinstance(row, dict)
        ],
        "polly": {"status": "not_run", "reason": "Polly comparison is implemented for the fixed-element template"},
        "toolchain": feedback.get("toolchains", {}),
        "benchmark": benchmark,
    }
