"""Fixed information ablations. Building a preview never contacts the model."""
from __future__ import annotations

import json
from pathlib import Path

from .candidate_patch import HEADERS, digest
from .generation_client import GenerationClient
from .workbench_policy import allowed_recommendation

PROTOCOL = "qwen-input-evidence-v30"
IMPLEMENTATION_FILES = (
    "Backend/evidence_study.py", "Backend/loop_evidence.py", "Backend/generation_client.py",
    "Backend/candidate_patch.py", "Backend/generated_runner.py", "Backend/generated_matrix.py",
    "Backend/benchmarker.py", "Backend/verification_feedback.py", "Backend/benchmark_stats.py",
    "Backend/session_service.py", "Backend/session_store.py", "Backend/session_api.py",
    "eval/qwen_evidence_study.py", "eval/evidence_study/corpus.json",
    "eval/contract_family_study.py",
)
PROFILES = {
    "code_summary": ("Код + итог проверки", False, False, False),
    "metrics_summary": ("Метрики + итог проверки", True, False, False),
    "recommendations_summary": ("Метрики и рекомендации + итог проверки", True, True, False),
    "code_counterexample": ("Код + контрпример", False, False, True),
    "metrics_counterexample": ("Метрики + контрпример", True, False, True),
    "recommendations_counterexample": ("Метрики, рекомендации и контрпример", True, True, True),
    "adaptive_metrics_counterexample": ("Отобранные метрики и контрпример", True, False, True),
    "adaptive_trusted_metrics_counterexample": ("Отобранные диагностики с достоверностью и контрпример", True, False, True),
}


def profile_catalog():
    return [{"id": name, "label": v[0], "metrics": v[1], "recommendations": v[2],
             "counterexample": v[3]} for name, v in PROFILES.items()]


def implementation_hash():
    root = Path(__file__).resolve().parents[1]
    paths = set(IMPLEMENTATION_FILES)
    paths.update(p.relative_to(root).as_posix() for p in (root / "Backend").rglob("*")
                 if p.is_file() and p.suffix in {".py", ".json", ".yaml", ".yml"})
    hashes = {path: digest((root / path).read_text(encoding="utf-8")) for path in sorted(paths)}
    return digest(json.dumps(hashes, sort_keys=True, separators=(",", ":")))


def diagnostic_feedback(feedback, contract=None):
    from .loop_evidence import compact_feedback
    return compact_feedback(feedback, contract)


def summary_feedback(feedback):
    from .loop_evidence import compact_feedback
    compact = compact_feedback(feedback)
    if compact is None:
        return None
    return {k: compact[k] for k in ("validation_passed", "failure_stage", "decision", "results", "vectorization_decision")} | {
        "sanitizers": [{"config": r.get("config"), "valid": r.get("valid")}
                       for r in feedback.get("sanitizers", [])]}


def matrix_geometry(contract):
    if contract.get("kind") != "matrix_dot_update":
        return None
    roles = contract["roles"]
    column_major = contract["layout"] == "column_major"
    return {"provenance": "recognized original AST, not candidate assumptions",
            "layout": contract["layout"], "scalar_type": contract["scalar_type"],
            "leading_dimension": {"parameter": roles["lda"], "runtime_value": None},
            "matrix_stride_elements": {"row_iteration": 1 if column_major else roles["lda"],
                                       "column_iteration": roles["lda"] if column_major else 1},
            "vector_stride_elements": 1,
            "matrix_first_element_index": f'{roles["start"]} * {roles["lda"]}' if column_major else roles["start"],
            "vector_first_element_index": roles["start"],
            "matrix_base_offset_elements": 0, "vector_base_offset_elements": 0,
            "pointer_alignment_modulo_32": None,
            "block_scheme": None, "block_scheme_reason": "SIMD blocking has not been chosen"}


def validate_profile(profile, seed=None):
    if profile != "standard" and profile not in PROFILES:
        raise ValueError("Неизвестный режим входных данных Qwen.")
    if seed is not None and (type(seed) is not int or not 0 <= seed <= 2147483647):
        raise ValueError("Seed должен быть целым числом от 0 до 2147483647.")
    if profile == "standard" and seed is not None:
        raise ValueError("Seed исследования задаётся вместе с экспериментальным режимом.")


def _checked_feedback(session, previous):
    """Only current-revision evidence; a duplicate can reuse identical checked code."""
    from .repair_context import checked_feedback
    return checked_feedback(session, previous)


def study_prompt(session, profile):
    from .loop_evidence import compact_loop
    from .generation_context import semantic_contract, apply_restart
    validate_profile(profile, session.get("study_seed"))
    _, metrics, recommendations, counterexample = PROFILES[profile]
    from .loop_evidence import prompt_evidence
    evidence = prompt_evidence(session)
    loops = evidence["loops"]
    selected = next((l for l in loops if l["id"] == session["selected_loop"]), None)
    if not selected:
        raise ValueError("Выберите существующий цикл.")
    from .repair_context import previous_candidate
    previous = previous_candidate(session)
    feedback = _checked_feedback(session, previous)
    contract = session.get("harness_contract") or {}
    # Valid input domain is common to all arms; algorithm advice and layout
    # summaries are NOT leaked via generation_guidance / the harness recipe.
    payload = {
        "prompt_strategy": PROTOCOL,
        "MODEL_INTERFACE": "cpp_dialogue_v1",
        "SAMPLING_PROFILE": session.get("generation_sampling_profile", "conservative"),
        "SOURCE": session["source"],
        "SELECTED_LOOP": {k: selected.get(k) for k in ("id", "function", "line")},
        "SOURCE_DEFINED_CALLS": evidence.get('call_graph'),
        "CONTRACT": semantic_contract(contract),
        "target": "AVX2, one CPU thread, exact FP, contraction off; pointer SIMD alignment is unknown",
        "allowed_headers": sorted(HEADERS),
        "attempt": len(session["attempts"]) + 1, "max_attempts": session["max_attempts"],
        "generation_seed": session.get("study_seed"),
        "PREVIOUS_CANDIDATE": None,
        "SEARCH_OBJECTIVE": session.get("success_objective", "confirmed_acceleration"),
    }
    from .tsvc_context import split_context
    context = split_context(session['source'])
    if context:
        payload['IMMUTABLE_ENVIRONMENT'],payload['SOURCE'] = context
    if previous:
        payload["PREVIOUS_CANDIDATE"] = {
            "candidate": previous["revisions"][-1]["code"] if previous.get("revisions") else None,
            "status": previous["status"],
            "feedback": summary_feedback(feedback),
        }
        if previous is not session["attempts"][-1]:
            payload["LAST_RESPONSE_ERROR"] = (session["attempts"][-1].get("error") or "No complete repair was returned")[:1000]
        if counterexample:
            payload["PREVIOUS_CANDIDATE"]["feedback"] = diagnostic_feedback(feedback, contract)
            if previous.get("error") and previous["status"] != "rejected":
                payload["PREVIOUS_CANDIDATE"]["diagnostic"] = previous["error"][:1500]
    if metrics:
        baseline = (session.get("baseline") or {}).get("compiler_feedback") or {}
        payload["METRICS"] = {
            "loops": [{**compact_loop(l), "egunov": l.get("egunov")} for l in loops[:16]],
            "loop_count": len(loops), "maximum_loops_shown": 16,
            "static_metrics": (session.get("analysis") or {}).get("metrics", [])[:64],
            "memory_geometry": matrix_geometry(contract),
            "compiler_baseline": {
                "reports": [{"compiler": r.get("compiler"), "compile_ok": r.get("compile_ok"),
                             "remarks": r.get("remarks", [])} for r in baseline.get("reports", [])],
                "gcc_cost_models": [{k: v for k, v in m.items() if k != "file"}
                                    for m in baseline.get("gcc_cost_models", [])],
                "flags": baseline.get("flags"), "packed_simd_present": baseline.get("packed_simd_present"),
            },
            "unknowns": session["evidence"].get("egunov"),
            "provenance": "AST summaries and compiler estimates, not a legality proof or measured speedup",
        }
        if not profile.startswith('adaptive_'):
            for report in payload['METRICS']['compiler_baseline']['reports']:
                report['remarks'] = report['remarks'][:8]
            payload['METRICS']['compiler_baseline']['gcc_cost_models'] = payload['METRICS']['compiler_baseline']['gcc_cost_models'][:16]
    if recommendations:
        issues = (session.get("analysis") or {}).get("issues", [])
        payload["RECOMMENDATIONS"] = [{k: i.get(k) for k in ("line", "category_id", "recommendation")}
                                      for i in issues if allowed_recommendation(i)][:16]
    if profile in {"adaptive_metrics_counterexample", "adaptive_trusted_metrics_counterexample"}:
        from .context_selection import select_context
        payload["METRICS"] = select_context(payload["METRICS"], selected["id"], feedback,
                                          trusted=profile == "adaptive_trusted_metrics_counterexample")
        if profile == "adaptive_trusted_metrics_counterexample" and feedback and previous:
            from .context_selection import candidate_compiler_context
            payload["METRICS"]["checked_candidate_compiler"] = candidate_compiler_context(
                feedback, previous["revisions"][-1]["code"])
    from .search_strategy import attach_search_plan
    attach_search_plan(payload, session)
    # Restart policy and semantic constraints are identical across all arms.
    apply_restart(payload, session, (lambda f: diagnostic_feedback(f, contract)) if counterexample else summary_feedback)
    from .search_feedback import attach_search_feedback
    attach_search_feedback(payload, session)
    from .repair_context import prepare_task
    instruction = prepare_task(payload)
    if counterexample:
        from .repair_context import attach_source_alias_witnesses
        attach_source_alias_witnesses(payload, loops)
    return GenerationClient.format_prompt(instruction + " ", payload)


def preview(session, profile="standard", *, loop_id=None, seed=None):
    from .loop_evidence import generation_prompt
    validate_profile(profile)
    doc = {**session, "evidence_profile": profile}
    if seed is not None:
        validate_profile(profile, seed)
        doc["study_seed"] = seed
    if loop_id:
        doc["selected_loop"] = loop_id
    prompt = generation_prompt(doc)
    messages = GenerationClient.messages(prompt)
    system_prompt = GenerationClient.system_prompt(prompt)
    return {"protocol": PROTOCOL if profile != "standard" else "workbench",
            "implementation_sha256": implementation_hash(),
            "profile": profile, "source_sha256": session["source_sha256"],
            "session_revision": session.get("revision"), "selected_loop": doc["selected_loop"],
            "system_prompt": system_prompt, "prompt": prompt, "request_messages": messages,
            "output_format": GenerationClient.output_format(prompt),
            "prompt_sha256": digest(json.dumps(messages, ensure_ascii=False)), "response_schema": GenerationClient.response_schema(prompt),
            "generation_parameters": GenerationClient.request_parameters(prompt),
            "input_utf8_bytes": sum(len(m["content"].encode()) for m in messages),
            "context_note": "UTF-8 bytes, not tokenizer tokens. No tokenizer or generation request was sent.",
            "model_request_sent": False}
