"""Select source evidence for a generation stage; never prescribe a rewrite."""
from __future__ import annotations


def select_context(metrics, selected_loop_id, feedback=None, *, trusted=False):
    """Keep the selected loop and loops sharing its referenced arrays.

    Selection uses extracted evidence and observed failure stages, not function
    names, benchmark identifiers, layouts, or a catalogue of transformations.
    The complete original source and candidate remain outside this summary.
    """
    loops = metrics.get("loops", [])
    selected = next((loop for loop in loops if loop.get("id") == selected_loop_id), None)
    if selected is None:
        raise ValueError("Selected loop is missing from evidence")
    variables = {a.get("variable") for a in selected.get("accesses", []) if a.get("variable")}
    related = [loop for loop in loops if loop is not selected and
               variables.intersection(a.get("variable") for a in loop.get("accesses", []))]
    callees = [loop for loop in loops if selected.get('function') and loop.get('called_from') == selected['function']]
    related = [loop for loop in related if loop not in callees]
    relevant = [selected, *callees[:3], *related[:max(0, 3-len(callees))]]
    stage = (feedback or {}).get("failure_stage")
    if (feedback or {}).get("validation_passed") is True:
        phase = "performance"
    elif stage == "sanitizer" or (trusted and ((feedback or {}).get("execution_failure") or {}).get("kind") == "out_of_bounds"):
        phase = "memory_failure"
    elif stage in {"correctness", "sanitizer_correctness"}:
        phase = "semantic_failure"
    elif stage in {"compile", "parse_candidate", "policy_rejected", "invalid_response"}:
        phase = "compile_failure"
    else:
        phase = "initial"

    structure_keys = ("id", "function", "line", "end_line", "induction", "lower", "upper", "step", "shape",
                      "called_from", "call_sites", "editable", "evidence_kind")
    result = {"loops": [{k: loop.get(k) for k in structure_keys} for loop in relevant],
              "loop_count": metrics.get("loop_count", len(loops)),
              "unknowns": metrics.get("unknowns"), "provenance": metrics.get("provenance")}
    groups = ["loop_structure"]
    # Correctness evidence is retained even during compile or memory repairs.
    result["memory_geometry"] = metrics.get("memory_geometry")
    for output, loop in zip(result["loops"], relevant):
        output["accesses"] = loop.get("accesses", [])
        output["dependencies"] = loop.get("dependencies", [])
        output["summary_limits"] = loop.get("summary_limits")
    groups.extend(("memory_accesses", "dependencies"))
    if phase in {"initial", "performance"}:
        def in_region(line):
            return isinstance(line, int) and any(isinstance(l.get('line'), int)
                and l['line'] <= line <= (l.get('end_line') or l['line']) for l in relevant)
        for output, loop in zip(result["loops"], relevant):
            output["floating_point_operations"] = loop.get("floating_point_operations")
            output["egunov"] = loop.get("egunov")
        result["static_metrics"] = [m for m in metrics.get("static_metrics", [])
                                    if in_region(m.get("line"))][:8]
        baseline = metrics.get("compiler_baseline") or {}
        result["compiler_baseline"] = {
            "reports": [{"compiler": report.get("compiler"), "compile_ok": report.get("compile_ok"),
                         "remarks": [m for m in report.get("remarks", []) if in_region(m.get('line'))][:4]}
                        for report in baseline.get("reports", [])],
            "gcc_cost_models": [m for m in baseline.get("gcc_cost_models", [])
                                if in_region(m.get("line"))][:4],
            "flags": baseline.get("flags"),
            "packed_simd_present": baseline.get("packed_simd_present"),
        }
        groups.append("compiler_cost_and_operations")
    result["selection"] = {
        "policy": "stage_call_graph_and_shared_arrays_v4", "phase": phase, "groups": groups,
        "selected_loop_id": selected_loop_id,
        "included_loop_ids": [loop.get("id") for loop in relevant],
        "omitted_loop_count": max(0, metrics.get("loop_count", len(loops)) - len(relevant)),
        "maximum_related_loops": 3,
        "scope": "information selection only; full source remains available",
    }
    if trusted:
        result = trusted_context(result, relevant, metrics, feedback)
    return result


def trusted_context(result, relevant, metrics, feedback):
    """Qualify evidence, without promoting static estimates into legality facts."""
    import copy
    result = copy.deepcopy(result)
    phase = result["selection"]["phase"]
    result["selection"]["policy"] = "stage_shared_arrays_and_provenance_v3"
    result["evidence_assessment"] = {
        "loop_structure": {"status": "extracted", "source": "libclang AST",
                           "limit": "Not a proof of dependence freedom or legal reordering."},
        "memory_accesses": {"status": "inferred", "source": "AST access expressions",
                            "limit": "Stride summaries do not prove runtime bounds, alignment or non-aliasing."},
        "dependencies": {"status": "hypothesis", "source": "conservative static data-flow analysis",
                         "limit": "A reported or absent dependence is not a legality proof. Check SOURCE and CONTRACT."},
        "compiler_remarks": {"status": "observed", "source": "Recorded compiler invocation",
                             "limit": "Applicable to the recorded flags and source region; not equivalence evidence."},
        "runtime_failure": {"status": "observed" if feedback and (feedback.get('execution_failure') or feedback.get('failed_cases'))
                            else "not_observed" if feedback and feedback.get('validation_passed') is True else "unknown",
                            "source": "Checked candidate native report",
                            "limit": "A tested input witnesses failure; passing finite tests is not a universal proof."},
    }
    # Legacy bytes/iteration and FLOP estimates may omit branches or typedefs.
    # Exact typed FP counts have their own source/unknown marker on each loop.
    result.pop("static_metrics", None)
    result["selection"]["omitted_legacy_metrics"] = len(metrics.get("static_metrics", []))
    result["selection"]["omission_reason"] = "Legacy estimates lack a certified type/path-aware unit. Typed AST counts remain explicit."
    baseline = copy.deepcopy(metrics.get("compiler_baseline") or {})
    def in_region(line):
        return isinstance(line, int) and any(isinstance(l.get("line"), int)
            and l["line"] <= line <= (l.get("end_line") or l["line"]) for l in relevant)
    if phase in {"initial", "performance"}:
        # Filter before bounding: helper diagnostics must not crowd out the kernel.
        result["compiler_baseline"] = {
            "reports": [{"compiler": r.get("compiler"), "compile_ok": r.get("compile_ok"),
                         "remarks": [m for m in r.get("remarks", []) if in_region(m.get("line"))][:6]}
                        for r in baseline.get("reports", [])],
            "gcc_cost_models": [m for m in baseline.get("gcc_cost_models", []) if in_region(m.get("line"))][:4],
            "flags": baseline.get("flags"), "packed_simd_present": baseline.get("packed_simd_present"),
        }
    return result


def candidate_compiler_context(feedback, code):
    from .candidate_patch import function_contract
    try:
        _, function, _ = function_contract(code)
        start, end = function.extent.start.line, function.extent.end.line
    except ValueError:
        return {"status": "unknown", "reason": "Candidate source region is unavailable."}
    compiler = feedback.get("compiler_feedback") or {}
    return {"status": "observed" if compiler else "unknown", "source_region": [start, end],
            "flags": compiler.get("flags"),
            "reports": [{"compiler": r.get("compiler"), "compile_ok": r.get("compile_ok"),
                         "remarks": [m for m in r.get("remarks", [])
                                     if isinstance(m.get("line"), int) and start <= m["line"] <= end][:6]}
                        for r in compiler.get("reports", [])],
            "packed_compute_operation_count": compiler.get("packed_compute_operation_count"),
            "limit": "Recorded candidate compilation; packed instructions require native checks and path review."}
