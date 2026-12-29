"""Loop-scoped input for generation; estimates and unknowns stay explicit."""
from __future__ import annotations

import json
from dataclasses import asdict

from .ast.data_flow import DataFlowAnalyzer
from .ast.extractor import LoopIRExtractor
from .evidence_pack import _json_value
from .vectorization_ir import access_patterns_from_loop
from .candidate_patch import function_contract
from .verification_feedback import failure_details, repair_guidance, annotated_case, input_context
from .workbench_policy import allowed_recommendation
import clang.cindex as clang


def loop_flops(source, *, all_functions=False):
    """Count typed arithmetic in straight loop bodies; never include the header."""
    tu, fn, _ = function_contract(source)
    counts = {}
    def walk(node):
        if node.kind in {clang.CursorKind.FOR_STMT, clang.CursorKind.WHILE_STMT}:
            children = list(node.get_children())
            body = children[-1] if children else None
            count = 0
            reason = None
            pending = [body] if body else []
            while pending:
                item = pending.pop()
                if item.kind in {clang.CursorKind.FOR_STMT, clang.CursorKind.WHILE_STMT, clang.CursorKind.IF_STMT,
                                  clang.CursorKind.SWITCH_STMT, clang.CursorKind.CONDITIONAL_OPERATOR, clang.CursorKind.CALL_EXPR}:
                    reason = "nested loop, conditional path or call has no constant per-iteration cost"
                    break
                operands = list(item.get_children())
                if item.type.get_canonical().spelling in {"double", "float", "long double"}:
                    if item.kind in {clang.CursorKind.BINARY_OPERATOR, clang.CursorKind.COMPOUND_ASSIGNMENT_OPERATOR} and len(operands) == 2:
                        operations = [t.spelling for t in item.get_tokens()
                                      if operands[0].extent.end.offset <= t.extent.start.offset < operands[1].extent.start.offset]
                        if any(op in {"+", "-", "*", "/", "+=", "-=", "*=", "/="} for op in operations):
                            count += 1
                    elif item.kind == clang.CursorKind.UNARY_OPERATOR and any(t.spelling in {"++", "--"} for t in item.get_tokens()):
                        count += 1
                pending.extend(operands)
            counts[node.location.line] = {"value": None if reason else count, "unit": "FP operations / original scalar iteration",
                                           "provenance": "typed libclang AST, + - * / and compound assignments", "reason": reason}
        for child in node.get_children():
            walk(child)
    functions = [n for n in tu.cursor.get_children() if n.kind == clang.CursorKind.FUNCTION_DECL
                 and n.is_definition() and n.location.file and n.location.file.name == fn.location.file.name] if all_functions else [fn]
    for function in functions:
        walk(function)
    return counts


def collect_loop_evidence(path):
    ir = LoopIRExtractor(path).extract()
    if ir is None:
        raise ValueError("Не удалось извлечь циклы.")
    loops = []
    try:
        flops = loop_flops(path.read_text(encoding="utf-8"), all_functions=True)
    except ValueError:
        flops = {}
    for name, function in ir.functions.items():
        dfg = DataFlowAnalyzer(function).analyze()
        for loop in function.loop_map.values():
            loops.append({
                "id": f"loop_{len(loops) + 1}", "function": name,
                "line": loop.line, "induction": loop.induction_var,
                "end_line": loop.line + max(0, len(loop.source_text.splitlines()) - 1),
                "lower": _json_value(asdict(loop.lower)) if loop.lower else None,
                "upper": _json_value(asdict(loop.upper)) if loop.upper else None,
                "step": loop.step, "shape": loop.shape.name,
                "source": loop.source_text,
                "accesses": [_json_value(asdict(a)) for a in access_patterns_from_loop(loop)],
                "dependencies": [_json_value(asdict(d)) for d in dfg.dependences_for_loop(loop.id)],
                "evidence_kind": "extracted_ast_summary_not_semantic_proof",
                "floating_point_operations": flops.get(loop.line),
            })
    return {"loops": loops, "floating_point_operations": None,
            "alignment": "type alignment is not SIMD alignment",
            "egunov": {"SPV": None, "U": None, "GS": None, "RU": None,
                       "reason": "Awaiting compiler cost evidence; runtime addresses are unknown."}}


def scope_to_target(source, evidence):
    """Follow source-defined calls; preserve formal accesses without alias claims."""
    import copy
    tu, target, _ = function_contract(source)
    definitions = {n.get_usr():n for n in tu.cursor.get_children()
        if n.kind == clang.CursorKind.FUNCTION_DECL and n.is_definition() and n.location.file and n.location.file.name == target.location.file.name}
    call_sites, visited = {}, {target.get_usr()}
    pending = [(target, 0)]
    while pending:
        caller, depth = pending.pop(0)
        if depth >= 4:
            continue
        for node in caller.walk_preorder():
            if node.kind != clang.CursorKind.CALL_EXPR or not node.referenced:
                continue
            callee = definitions.get(node.referenced.get_usr())
            if callee is None:
                continue
            site = {'caller':caller.spelling, 'line':node.location.line,
                'bindings':dict(zip((p.spelling for p in callee.get_arguments()),
                    (' '.join(t.spelling for t in arg.get_tokens()) for arg in node.get_arguments()))),
                'provenance':'source call AST; expressions are not evaluated and aliases are not inferred'}
            call_sites.setdefault(callee.spelling, []).append(site)
            if callee.get_usr() not in visited:
                visited.add(callee.get_usr()); pending.append((callee, depth+1))
    result = copy.deepcopy(evidence)
    own = [l for l in result['loops'] if l['function'] == target.spelling]
    if not own:
        own = [{'id':'statement_region', 'function':target.spelling, 'line':target.extent.start.line,
                'end_line':target.extent.end.line, 'shape':'statement region; inspect source-defined calls',
                'evidence_kind':'source_statement_region', 'editable':True}]
    called = [{**l, 'called_from':target.spelling, 'call_sites':call_sites[l['function']], 'editable':False}
              for l in result['loops'] if l['function'] != target.spelling and l['function'] in call_sites]
    result.update(loops=own+called, call_graph_version=1, call_graph={
        'target':target.spelling, 'source_defined_calls':call_sites, 'maximum_depth':4,
        'limit':'Only SOURCE is editable. Callee accesses use formal names; bindings do not prove dependence freedom.'})
    return result


def prompt_evidence(session):
    """Upgrade old saved summaries without altering their historical checks."""
    from .tsvc_context import source_case
    if not source_case(session['source']) or session['evidence'].get('call_graph_version') == 1:
        return session['evidence']
    current = _current_tsvc_evidence(session['source'])
    selected = session.get('selected_loop')
    if selected and selected not in {l['id'] for l in current['loops']}:
        # Preserve a legacy ID only when the target has exactly one region;
        # fresh line numbers and callees still come from the actual source AST.
        own = [l for l in current['loops'] if not l.get('called_from')]
        if len(own)==1:
            import copy
            current=copy.deepcopy(current)
            current['loops'][0]['id']=selected
    return current


from functools import lru_cache
@lru_cache(maxsize=32)
def _current_tsvc_evidence(source):
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix='qwen-call-evidence-') as directory:
        path = Path(directory)/'source.cpp'
        path.write_text(source, encoding='utf-8')
        return scope_to_target(source, collect_loop_evidence(path))


def compact_loop(loop):
    from .ast.ir import DependenceKind
    def kind_name(dependence):
        value = dependence.get("kind")
        try:
            return DependenceKind(value).name
        except (ValueError, TypeError):
            return value if isinstance(value, str) else "UNKNOWN"
    result = {k: loop.get(k) for k in ("id", "function", "line", "end_line", "induction", "lower", "upper", "step", "shape",
                                      "evidence_kind", "floating_point_operations", "called_from", "call_sites", "editable")}
    result["accesses"] = [{k: a.get(k) for k in ("variable", "access", "index_expression", "dtype",
                           "vectorized_dimension", "inner_stride", "block_stride", "alignment_guarantee")}
                          for a in loop.get("accesses", [])[:16]]
    result["dependencies"] = [{"kind": kind_name(d), **{k: d.get(k) for k in
                              ("source_var", "sink_var", "distance", "loop_level", "is_loop_carried", "is_scalar", "reduction_op", "reason")}}
                              for d in loop.get("dependencies", [])[:16]]
    result["summary_limits"] = {"access_count": len(loop.get("accesses", [])), "dependency_count": len(loop.get("dependencies", [])),
                                "maximum_shown_per_kind": 16, "full_code_in_SOURCE": True}
    return result


def generation_prompt(session, user_note="", *, base_attempt=None, patch=False):
    session = {**session, 'evidence':prompt_evidence(session)}
    profile = session.get("evidence_profile", "standard")
    if profile != "standard":
        from .evidence_study import study_prompt
        if user_note or base_attempt is not None or patch:
            raise ValueError("Режим исследования использует одинаковое переписывание функции без ручных подсказок и выбора основы.")
        return study_prompt(session, profile)
    selected = next((l for l in session["evidence"]["loops"] if l["id"] == session["selected_loop"]), None)
    if selected is None:
        raise ValueError("Выберите существующий цикл.")
    # Preserve all code in the original function; only bounded diagnostic summaries.
    from .repair_context import previous_candidate
    previous = session["attempts"][base_attempt - 1] if base_attempt is not None else previous_candidate(session)
    last = None
    if previous:
        revision = previous["revisions"][-1] if previous["revisions"] else None
        from .repair_context import checked_attempt
        checked = checked_attempt(session, previous) or previous
        feedback = (checked.get("confirmation") or checked.get("feedback")) if (checked.get("revisions")
                    and checked.get("checked_revision") == checked["revisions"][-1]["number"]) else None
        if not feedback and previous["status"] == "rejected" and previous.get("error"):
            feedback = {"validation_passed": False, "failure_stage": "manual_review", "error": previous["error"]}
        last = {"candidate": revision["code"] if revision else None,
                "status": previous["status"], "feedback": compact_feedback(feedback, session.get("harness_contract")),
                "feedback_from_attempt": checked["number"] if feedback else None,
                "error": previous.get("error")}
    payload = {
        "MODEL_INTERFACE": "cpp_dialogue_v1",
        "SAMPLING_PROFILE": session.get("generation_sampling_profile", "conservative"),
        "SOURCE": session["source"], "SELECTED_LOOP": compact_loop(selected),
        "EVIDENCE": {"egunov": session["evidence"].get("egunov"),
                     "compiler_feedback": (session.get("baseline") or {}).get("compiler_feedback"),
                     "static_metrics": [{**m, "evidence": "static_estimate"} for m in (session["analysis"] or {}).get("metrics", [])
                                        if m.get("line") == selected["line"]][:8],
                     "alignment": "Use unaligned loads; pointer/row alignment has no runtime guarantee.",
                     "scalar_loop_operations": [{"line": l["line"], "induction": l.get("induction"),
                            "operations": l.get("floating_point_operations")} for l in session["evidence"]["loops"][:8]],
                     "target": "AVX2, single CPU thread, exact FP, contraction off"},
        "RECOMMENDATIONS": [{k: i.get(k) for k in ("line", "category_id", "recommendation")}
                            for i in sorted((i for i in (session["analysis"] or {}).get("issues", []) if allowed_recommendation(i)),
                                            key=lambda i: i.get("category_id") != "MATRIX_RESTRUCTURE")][:8],
        "PREVIOUS_CANDIDATE": last,
        "base_attempt": previous["number"] if previous else None,
        "REPAIR_GUIDANCE": repair_guidance(feedback, session.get("harness_contract")) if previous else None,
        "HISTORY": [{"attempt": a["number"], "status": a["status"],
                     "hash": a["revisions"][-1]["sha256"] if a["revisions"] else None}
                    for a in session["attempts"]],
        "USER_NOTE": user_note,
        "allowed_headers": ["immintrin.h", "cstdint", "cstddef", "cstring"],
        "attempt": len(session["attempts"]) + 1,
        "max_attempts": session["max_attempts"],
        "SEARCH_OBJECTIVE": session.get("success_objective", "confirmed_acceleration"),
        "harness_contract": session.get("harness_contract"),
        "AVX2_LANES": {"double": 4, "float": 8, "int32": 8},
    }
    from .tsvc_context import split_context
    context = split_context(session['source'])
    if context:
        payload['IMMUTABLE_ENVIRONMENT'],payload['SOURCE'] = context
    if base_attempt is not None and last and last["feedback"] and last["feedback"].get("validation_passed") is True:
        payload["prompt_strategy"] = "targeted_repair_of_checked_base_v1"
        payload["SELECTED_LOOP"] = {k: payload["SELECTED_LOOP"].get(k) for k in ("id", "function", "line", "induction")}
        payload["EVIDENCE"] = {"target": "AVX2, single thread, exact FP", "base_passed_recorded_correctness": True}
        payload["RECOMMENDATIONS"] = []
        contract = session.get("harness_contract") or {}
        payload["harness_contract"] = {k: contract.get(k) for k in ("kind", "scalar_type", "layout", "roles", "alias_cases", "size_domain", "floating_point_policy")}
        payload["HISTORY"] = {"attempts_used": len(session["attempts"]), "full_history_saved": True}
        payload["EDIT_SCOPE"] = "Use PREVIOUS_CANDIDATE as the complete base; make only the requested local edit. The new code must pass fresh verification. Do not import later rejected candidates."
    from .generation_context import semantic_contract, apply_restart
    from .repair_context import attach_source_alias_witnesses
    attach_source_alias_witnesses(payload, session["evidence"]["loops"])
    payload["CONTRACT"] = semantic_contract(session.get("harness_contract"))
    payload["harness_contract"] = {k: v for k, v in (payload["harness_contract"] or {}).items()
                                   if k not in {"generation_guidance", "input_recipe", "benchmark_geometry"}}
    if base_attempt is None and not patch:
        apply_restart(payload, session, lambda f: compact_feedback(f, session.get("harness_contract")))
        from .search_feedback import attach_search_feedback
        attach_search_feedback(payload, session)
    # Raw GCC dumps and complete attempts are retained in the store, not stuffed in every prompt.
    if payload["EVIDENCE"].get("compiler_feedback"):
        feedback = payload["EVIDENCE"]["compiler_feedback"]
        payload["EVIDENCE"]["compiler_feedback"] = {
            "reports": [{"compiler": r.get("compiler"), "compile_ok": r.get("compile_ok"),
                         "remarks": r.get("remarks", [])[:4]} for r in feedback.get("reports", [])],
            "packed_simd_present": feedback.get("packed_simd_present"), "flags": feedback.get("flags")}
    if patch:
        if not previous or not previous["revisions"]:
            raise ValueError("Для точечных правок нужна основа с полным кодом.")
        payload = {"prompt_strategy": "targeted_patch_v1", "SOURCE": session["source"],
                   "BASE_CANDIDATE": previous["revisions"][-1]["code"], "base_attempt": previous["number"],
                   "USER_NOTE": user_note, "base_feedback": compact_feedback(previous.get("confirmation") or previous.get("feedback")),
                   "attempt": len(session["attempts"]) + 1, "max_attempts": session["max_attempts"],
                   "CONTRACT": semantic_contract(session.get("harness_contract")),
                   "EDIT_SCOPE": "Return literal search/replacement edits only for the requested corrections. Keep every other line unchanged."}
    note = "Review guidance within the same signature/FP contract: " + user_note + "\n" if user_note else ""
    if patch:
        from .generation_client import GenerationClient
        return GenerationClient.format_prompt(note, payload)
    repair = "Failure to repair before benchmarking: " + json.dumps(payload["REPAIR_GUIDANCE"], ensure_ascii=False) + "\n" if payload["REPAIR_GUIDANCE"] else ""
    if payload["REPAIR_GUIDANCE"]:
        payload["OUTPUT_CHECKLIST"] = "Implement a code correction before explaining the actual changed statements."
    from .repair_context import prepare_task
    if previous and base_attempt is None and previous is not session["attempts"][-1]:
        payload["LAST_RESPONSE_ERROR"] = (session["attempts"][-1].get("error") or "No complete repair was returned")[:1000]
    from .generation_context import CONTRACT_SEARCH_POLICY
    from .search_strategy import attach_search_plan

    if session.get("search_policy") == CONTRACT_SEARCH_POLICY:
        # The public replay decoder and repair choice need the opt-in policy
        # and harness domain before deriving FAILURE_FOCUS.
        attach_search_plan(payload, session)
        instruction = prepare_task(payload)
    else:
        instruction = prepare_task(payload)
        attach_search_plan(payload, session)
    from .generation_client import GenerationClient
    return GenerationClient.format_prompt(repair + note + instruction + " ", payload)


def compact_feedback(feedback, contract=None):
    if not feedback:
        return None
    failure = failure_details(feedback)
    if failure and not failure.get("replay"):
        context = input_context(contract, failure.get("arguments"))
        if context:
            failure = {**failure, "input": context}
    validation = feedback.get("validation_passed")
    if validation is None and feedback.get("failure_stage") in {"parse_candidate", "compile", "sanitizer", "sanitizer_correctness", "correctness", "verification_matrix"}:
        # A rejected native parse/compile result is a known failure, not missing
        # evidence. Preserve immutable reports while normalizing model feedback.
        validation = False
    return {"validation_passed": validation,
            "failure_stage": feedback.get("failure_stage"),
            "error": failure["kind"] if failure else (feedback.get("error") or "")[:1500],
            "execution_failure": {k: v for k, v in failure.items() if k != "raw_log"} if failure else None,
            "decision": feedback.get("decision"),
            "vectorization_decision": feedback.get("vectorization_decision"),
            "results": [{k: row.get(k) for k in ("config", "valid", "speedup", "speedup_ci_low", "speedup_ci_high", "speedup_cv", "sample_count")}
                        for row in feedback.get("results", [])],
            "sanitizers": [{"config": row.get("config"), "valid": row.get("valid"),
                            "failed_case_count": sum(c.get("valid") is False for c in row.get("cases", []))}
                           for row in feedback.get("sanitizers", [])],
            "failed_cases": [{"config": row.get("config"), **annotated_case(c, contract)}
                             for row in [*feedback.get("sanitizers", []), *feedback.get("results", [])]
                             for c in row.get("cases", []) if c.get("valid") is False][:2]}
