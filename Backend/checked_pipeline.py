"""LLM selection over checked plans, followed by deterministic runner verification."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Protocol

from .benchmark_queue import BenchmarkQueueClient
from .candidate_verifier import CandidateVerifier
from .checked_compiler_feedback import offered_loop_feedback
from .checked_transformations import (
    PlanRejected, REGISTERED_TEMPLATES, TransformationPlan,
    apply_checked_plan, discover_checked_plans,
)


class PlanModel(Protocol):
    enabled: bool

    def _call_llm(
        self, prompt: str, system_prompt: str = "", *,
        response_schema: dict[str, object] | None = None,
    ) -> str: ...


_SYSTEM_PROMPT = (
    "You select one of the offered, mechanically checked C++ loop transformation "
    "plans. Return only JSON matching the schema. Never return C++ code. "
    "Compiler messages are diagnostic hints, not proof of safety. "
    "The offered plans already passed static preconditions, but runtime correctness "
    "still requires runner verification. Select alias_versioning.v1 for possible "
    "pointer overlap, branch_to_conditional.v1 for a supported branch, and "
    "invariant_hoist.v1 for a supported invariant expression, and "
    "split_fixed_element.v1 when a fixed-element read changes at its write iteration, "
    "when that matches "
    "the compiler evidence. Set status=selected and copy every field of exactly "
    "one offered plan in that case. If both compilers already vectorize the "
    "target loop, do not claim that aliasing caused a vectorization refusal. "
    "Set status=unsupported, template_id=none, "
    "offsets=-1, guarded_sources=[] only if no offered plan addresses the blocker."
)


def _selection_schema(plans: tuple[TransformationPlan, ...]) -> dict[str, object]:
    return {
        "type": "object", "additionalProperties": False,
        "required": ["status", "template_id", "loop_offset", "node_offset", "guarded_sources", "reason"],
        "properties": {
            "status": {"type": "string", "enum": ["selected", "unsupported"]},
            "template_id": {"type": "string", "enum": sorted({"none", *(p.template_id for p in plans)})},
            "loop_offset": {"type": "integer", "enum": sorted({-1, *(p.loop_offset for p in plans)})},
            "node_offset": {"type": "integer", "enum": sorted({-1, *(p.node_offset for p in plans)})},
            "guarded_sources": {
                "type": "array", "items": {
                    "type": "string", "enum": sorted({name for p in plans for name in p.guarded_sources}) or ["none"],
                },
            },
            "reason": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
    }


def _read_selection(raw: str, plans: tuple[TransformationPlan, ...]) -> tuple[TransformationPlan | None, str]:
    try:
        answer = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise PlanRejected("model_json", "model response is not JSON") from exc
    expected = {"status", "template_id", "loop_offset", "node_offset", "guarded_sources", "reason"}
    if not isinstance(answer, dict) or set(answer) != expected:
        raise PlanRejected("model_schema", "model response has missing or extra fields")
    reason = answer["reason"]
    if not isinstance(reason, str) or not 1 <= len(reason) <= 1000:
        raise PlanRejected("model_schema", "reason must contain 1 to 1000 characters")
    if answer["status"] == "unsupported":
        if any((answer["template_id"] != "none", answer["loop_offset"] != -1,
                answer["node_offset"] != -1, answer["guarded_sources"] != [])):
            raise PlanRejected("model_schema", "unsupported must have empty plan fields")
        return None, reason
    if answer["status"] != "selected":
        raise PlanRejected("model_schema", "invalid selection status")
    candidate = next((plan for plan in plans if (
        plan.template_id == answer["template_id"]
        and type(answer["loop_offset"]) is int and plan.loop_offset == answer["loop_offset"]
        and type(answer["node_offset"]) is int and plan.node_offset == answer["node_offset"]
        and isinstance(answer["guarded_sources"], list)
        and list(plan.guarded_sources) == answer["guarded_sources"]
    )), None)
    if candidate is None:
        raise PlanRejected("unoffered_plan", "model selected a plan outside the discovered catalog")
    return candidate, reason


class CheckedPipeline:
    def __init__(self, model: PlanModel, benchmark_client: BenchmarkQueueClient | None):
        self.model = model
        self.verifier = CandidateVerifier(benchmark_client)

    def run(
        self, source: str, *, analysis_facts: list[str] | None = None,
        max_attempts: int = 2,
    ) -> dict[str, object]:
        if not self.model.enabled:
            return {"status": "model_unavailable", "accepted_plan": None, "attempts": []}
        if max_attempts not in (1, 2, 3):
            raise ValueError("max_attempts must be between 1 and 3")
        try:
            plans = discover_checked_plans(source)
        except PlanRejected as exc:
            return {"status": "unsupported_source", "reason": str(exc), "attempts": []}
        client = self.verifier.client
        if client is None or not callable(getattr(client, "compiler_report", None)):
            return {"status": "compiler_feedback_unavailable", "accepted_plan": None,
                    "reason": "isolated runner has no compiler report operation", "attempts": []}
        try:
            report_job = client.compiler_report(source)
        except Exception as exc:
            return {"status": "compiler_feedback_unavailable", "accepted_plan": None,
                    "reason": str(exc)[:300], "attempts": []}
        feedback = report_job.get("compiler_feedback")
        reports = feedback.get("reports") if isinstance(feedback, dict) else None
        if (
            report_job.get("success") is not True or not isinstance(reports, list)
            or {item.get("compiler") for item in reports if isinstance(item, dict)} != {"GCC", "Clang"}
            or any(not isinstance(item, dict) or item.get("compile_ok") is not True
                   for item in reports)
        ):
            return {"status": "compiler_feedback_unavailable", "accepted_plan": None,
                    "reason": str(report_job.get("error", "GCC and Clang reports are required"))[:300],
                    "compiler_feedback": feedback, "attempts": []}
        if not plans:
            return {"status": "no_safe_plan", "accepted_plan": None,
                    "compiler_feedback": feedback, "attempts": []}
        try:
            loop_feedback = offered_loop_feedback(source, plans, feedback)
        except (PlanRejected, ValueError) as exc:
            return {"status": "compiler_feedback_unavailable", "accepted_plan": None,
                    "reason": str(exc), "attempts": []}
        if all(
            {item["compiler"] for item in loop["compilers"] if item["status"] == "vectorized"}
            == {"GCC", "Clang"}
            for loop in loop_feedback
        ):
            return {"status": "already_vectorized", "accepted_plan": None,
                    "compiler_feedback": feedback, "loop_feedback": loop_feedback,
                    "attempts": []}
        offers = [asdict(plan) for plan in plans]
        context = {
            "source": source,
            "offered_plans": offers,
            "template_catalog": [asdict(spec) for spec in REGISTERED_TEMPLATES],
            "compiler_feedback": loop_feedback,
            "caller_analysis_notes": list(analysis_facts or ()),
        }
        attempts: list[dict[str, object]] = []
        seen: set[TransformationPlan] = set()
        for _ in range(max_attempts):
            prompt = json.dumps({**context, "previous_rejections": attempts}, ensure_ascii=False)
            try:
                raw = self.model._call_llm(
                    prompt, _SYSTEM_PROMPT, response_schema=_selection_schema(plans),
                )
                selected, reason = _read_selection(raw, plans)
                if selected is None:
                    return {"status": "model_declined", "reason": reason,
                            "accepted_plan": None, "attempts": attempts,
                            "offered_plans": offers, "compiler_feedback": feedback}
                if selected in seen:
                    raise PlanRejected("duplicate_plan", "model repeated a rejected plan")
                seen.add(selected)
                applied = apply_checked_plan(source, selected)
            except PlanRejected as exc:
                attempts.append({"status": "rejected", "code": exc.code, "reason": str(exc)})
                continue
            except (OSError, ValueError, KeyError, TypeError) as exc:
                attempts.append({"status": "model_error", "reason": str(exc)[:300]})
                break
            verification = self.verifier.verify(source, applied.code, checked_plan=selected)
            attempts.append({
                "status": verification.status, "plan": asdict(selected),
                "model_reason": reason, "verification_stage": verification.stage,
                "verification_detail": verification.detail,
            })
            if verification.status == "verified":
                benchmark = verification.benchmark_result or {}
                candidate_feedback = benchmark.get("compiler_feedback")
                vectorization = (
                    candidate_feedback.get("comparison")
                    if isinstance(candidate_feedback, dict) else None
                )
                speeds = [
                    {"compiler": item.get("config"), "speedup": item.get("speedup")}
                    for item in benchmark.get("results", [])
                    if isinstance(item, dict)
                ]
                return {
                    "status": "verified", "accepted_plan": asdict(selected),
                    "candidate_code": applied.code,
                    "changed_bytes": {"start": applied.start_byte, "end": applied.end_byte},
                    "correctness": "verified", "vectorization": vectorization or "unavailable",
                    "performance": speeds, "benchmark": benchmark,
                    "compiler_feedback": feedback,
                    "attempts": attempts, "offered_plans": offers,
                }
            if verification.status in {"unsupported", "timeout", "infrastructure_error"}:
                break
        return {"status": "no_verified_plan", "accepted_plan": None,
                "attempts": attempts, "offered_plans": offers,
                "compiler_feedback": feedback}
