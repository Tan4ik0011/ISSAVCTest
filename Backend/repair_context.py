"""Turn observed verifier output into an explicit, bounded repair request.

No transformation recipes, benchmark-name branches or inferred failure causes.
Exact replay bytes and full native logs remain in the immutable checked report.
"""
from __future__ import annotations

import copy
import re

from .candidate_patch import function_digest, digest


def checked_attempt(session, previous):
    if not previous or not previous.get("revisions"):
        return None
    revision = previous["revisions"][-1]
    for attempt in [previous, *reversed(session["attempts"][:-1])]:
        revisions = attempt.get("revisions", [])
        if not revisions or attempt.get("checked_revision") != revisions[-1]["number"]:
            continue
        checked = revisions[-1]
        match = checked["sha256"] == revision["sha256"]
        if not match and previous.get("status") == "duplicate":
            try:
                match = ((checked.get("function_sha256") or function_digest(checked["code"])) ==
                         (revision.get("function_sha256") or function_digest(revision["code"])))
            except ValueError:
                pass
        if match:
            if attempt.get("confirmation") or attempt.get("feedback"):
                return attempt
    return None


def checked_feedback(session, previous):
    attempt = checked_attempt(session, previous)
    return (attempt.get("confirmation") or attempt.get("feedback")) if attempt else None


def previous_candidate(session):
    attempts = session.get("attempts", [])
    if not attempts:
        return None
    latest = attempts[-1]
    if latest.get("revisions"):
        return latest
    # A malformed repair must not erase the last real failing function.
    return next((a for a in reversed(attempts[:-1]) if a.get("revisions")
                 and a.get("checked_revision") == a["revisions"][-1]["number"]
                 and (a.get("confirmation") or a.get("feedback") or {}).get("validation_passed") is False), latest)


def _relations(pointers):
    first, relationships = {}, []
    for name, pointer in pointers.items():
        buffer = pointer.get("buffer_id")
        offset = pointer.get("offset_elements")
        if buffer is None or not isinstance(offset, int):
            continue
        if buffer not in first:
            first[buffer] = (name, offset)
            continue
        base, initial_offset = first[buffer]
        delta = offset - initial_offset
        relationships.append(f"{name} = {base}" + (f" {'+' if delta > 0 else '-'} {abs(delta)} elements" if delta else ""))
    return relationships


def _small_replay(replay, first_index=None, first_buffer=None):
    result = {k: copy.deepcopy(replay.get(k)) for k in ("version", "parameters", "pointers", "harness_controls")}
    result["pointer_relations"] = _relations(replay.get("pointers", {}))
    result["initial_values"] = {}
    # A prompt may be rendered after feedback was already compacted. Retain
    # only recorded elements, rather than losing them or reconstructing arrays.
    if not replay.get("buffers") and replay.get("initial_values"):
        for name, buffer in list(replay["initial_values"].items())[:32]:
            if not isinstance(buffer, dict):
                continue
            elements = [{"backing_index": item["backing_index"], "value": item["value"]}
                        for item in buffer.get("elements", [])[:32]
                        if isinstance(item, dict) and "value" in item
                        and type(item.get("backing_index")) is int
                        and item["backing_index"] >= 0]
            result["initial_values"][name] = {
                "element_type": buffer.get("element_type"),
                "length_elements": buffer.get("length_elements"),
                "elements": elements, "partial": buffer.get("partial", True),
            }
    for name, buffer in replay.get("buffers", {}).items():
        values = buffer.get("values", [])
        indices = set(range(min(4, len(values))))
        if name == first_buffer:
            try:
                index = int(first_index)
                indices.update(range(max(0, index - 2), min(len(values), index + 3)))
            except (ValueError, TypeError):
                pass
        result["initial_values"][name] = {"element_type": buffer.get("element_type"),
            "length_elements": buffer.get("length_elements"),
            "elements": [{"backing_index": i, "value": values[i]} for i in sorted(indices)],
            "partial": len(indices) < buffer.get("length_elements", len(values))}
    result["full_replay_saved_in_report"] = True
    return result


def compact_model_feedback(feedback):
    if feedback is None:
        return None
    result = copy.deepcopy(feedback)
    native = result.get("execution_failure") or {}
    if native.get("replay"):
        native["replay"] = _small_replay(native["replay"])
    for case in result.get("failed_cases", []):
        if case.get("replay"):
            difference = case.get("counterexample") or {}
            case["replay"] = _small_replay(case["replay"], difference.get("first_index"), difference.get("first_buffer"))
    return result


def _public_tsvc_arguments(arguments, contract):
    """Decode recorded public argv; do not reconstruct unrecorded arrays."""
    if not isinstance(contract, dict) or contract.get("kind") != "tsvc_context":
        return None
    if not isinstance(arguments, list) or len(arguments) != 5:
        return None
    if any(type(value) is not int and (
        not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,10}", value)
    ) for value in arguments):
        return None
    try:
        n, offset, seed, profile, pattern = map(int, arguments)
    except (TypeError, ValueError):
        return None
    if not (40 <= n <= 32000 and n % 40 == 0 and 0 <= offset <= 7
            and 0 <= seed < 2**32 and 0 <= profile < 50 and 0 <= pattern <= 4):
        return None
    return {"parameters": {"n": str(n)}, "public_harness_controls": {
        "offset": offset, "data_seed": seed, "profile": profile, "index_pattern": pattern,
    }, "input_values_recorded": False,
        "input_provenance": (
            "Recorded public TSVC harness argv; initial buffers not inferred"
        )}


def failure_focus(feedback, candidate, contract=None):
    if not feedback or feedback.get("validation_passed") is not False:
        return None
    native = feedback.get("execution_failure") or {}
    case = next(iter(feedback.get("failed_cases", [])), {})
    replay = native.get("replay") or case.get("replay") or case.get("input") or native.get("input") or {}
    stage = feedback.get("failure_stage")
    kind = native.get("kind") or ("output_mismatch" if stage in {"correctness", "sanitizer_correctness"} else "verification_failure")
    focus = {"stage": stage, "kind": kind,
        "case_id": native.get("case_id") or case.get("case_id"), "parameters": replay.get("parameters"),
        "pointer_relations": _relations(replay.get("pointers", {})),
        "first_difference": case.get("counterexample"),
        "memory_action": native.get("memory_action"), "access_bytes": native.get("access_bytes"),
        "allocation_bytes": native.get("allocation_bytes"), "access_offset_bytes": native.get("access_offset_bytes"),
        "overrun_bytes": native.get("overrun_bytes"),
        "source_location": native.get("source_location")}
    if contract is not None:
        if not replay.get("parameters"):
            recorded = _public_tsvc_arguments(
                native.get("arguments") or case.get("arguments"), contract
            )
            if recorded:
                focus.update(recorded)
        if replay.get("buffers") or replay.get("initial_values"):
            difference = case.get("counterexample") or {}
            small = _small_replay(
                replay, difference.get("first_index"), difference.get("first_buffer")
            )
            focus["initial_values"] = small.get("initial_values") or {}
            focus["input_values_recorded"] = bool(focus["initial_values"])
            focus["input_provenance"] = (
                "Bounded recorded public pre-execution input snapshot"
            )
    if native.get("runtime_error"):
        focus["runtime_error"] = native["runtime_error"]
    location = native.get("source_location") or {}
    if candidate and location.get("file") == "candidate.cpp" and location.get("line"):
        lines = [line for line in candidate.splitlines() if not re.match(r"\s*#\s*include\b", line)]
        index = location["line"] - 1
        focus["candidate_lines"] = [{"line": i + 1, "code": lines[i]} for i in
                                    range(max(0, index - 1), min(len(lines), index + 2))]
    if feedback.get("error") and not native:
        focus["diagnostic"] = feedback["error"]
    return focus


def observed_failure_text(focus):
    if not focus:
        return ""
    lines = ["Observed failure: " + str(focus.get("kind")) + "; case " + str(focus.get("case_id")) + "."]
    if focus.get("parameters"):
        lines.append("Function arguments: " + ", ".join(f"{name}={value}" for name, value in focus["parameters"].items()) + ".")
    if focus.get("pointer_relations"):
        lines.append("Actual pointer relationships: " + "; ".join(focus["pointer_relations"]) + ".")
    difference = focus.get("first_difference") or {}
    if difference:
        locations = difference.get("parameter_locations") or []
        where = ", ".join(f"{p['parameter']}[{p['index_from_pointer']}]" for p in locations)
        if not where:
            where = f"backing buffer {difference.get('first_buffer')}[{difference.get('first_index')}]"
        lines.append(f"First wrong output at {where}: expected {difference.get('first_expected')}, got {difference.get('first_actual')}.")
    if focus.get("source_location"):
        where = focus["source_location"]
        lines.append(f"Sanitizer reports {where['file']} line {where['line']}; access {focus.get('access_bytes')} bytes.")
    if focus.get("allocation_bytes") is not None:
        lines.append(f"Reported allocation: {focus['allocation_bytes']} bytes; access starts at byte offset {focus['access_offset_bytes']}; overrun {focus['overrun_bytes']} bytes.")
    return "\n" + "\n".join(lines) + "\n"


def attach_source_alias_witnesses(payload, loops):
    from .alias_witness import source_alias_witnesses
    feedback = (payload.get("PREVIOUS_CANDIDATE") or {}).get("feedback") or {}
    replay = (feedback.get("execution_failure") or {}).get("replay")
    if not replay:
        replay = next((c.get("replay") or c.get("input") for c in feedback.get("failed_cases", [])
                       if c.get("replay") or c.get("input")), None)
    if replay:
        payload["SOURCE_ALIAS_WITNESSES"] = source_alias_witnesses(loops, replay)


def prepare_task(payload):
    previous = payload.get("PREVIOUS_CANDIDATE") or {}
    feedback = previous.get("feedback")
    payload["TASK"] = "generate_candidate"
    if payload.get("RESTART"):
        payload["TASK"] = "restart_from_source"
        instruction = "Generate a new implementation from SOURCE after the repeated candidate. Correct the observed failures; changing comments, formatting or include lists does not change the function."
    elif feedback and feedback.get("validation_passed") is False and previous.get("candidate"):
        payload["TASK"] = "repair_failed_candidate"
        if payload.get("MODEL_INTERFACE") == "cpp_dialogue_v1":
            instruction = "Your previous candidate failed verification. Return the complete corrected C++ function using FAILURE_FOCUS, preserving SOURCE semantics on every valid input."
        else:
            instruction = "Your previous candidate failed verification. Repair the actual C++ code using FAILURE_FOCUS. Name the wrong statement and give edits with start_line, end_line and replacement using NUMBERED_CANDIDATE. Preserve SOURCE semantics on all valid inputs. Fix correctness before further optimization. An explanation without executable edits is not a repair."
            lines = [line for line in previous["candidate"].splitlines() if not re.match(r"\s*#\s*include\b", line)]
            payload["NUMBERED_CANDIDATE"] = [{"line": i + 1, "code": line} for i, line in enumerate(lines)]
        payload["candidate_version"] = digest(previous["candidate"])
    else:
        instruction = "Generate a correct optimized implementation of SOURCE. Preserve its complete input contract."
    if feedback and feedback.get("validation_passed") is False:
        from .generation_context import CONTRACT_SEARCH_POLICY
        replay_contract = (payload.get("PUBLIC_REPLAY_CONTRACT")
                           if (payload.get("GENERATION_PLAN") or {}).get("policy")
                           == CONTRACT_SEARCH_POLICY else None)
        payload["FAILURE_FOCUS"] = failure_focus(
            feedback, previous.get("candidate"), replay_contract
        )
        instruction += observed_failure_text(payload["FAILURE_FOCUS"])
    if previous.get("feedback"):
        previous["feedback"] = compact_model_feedback(previous["feedback"])
    for failed in (payload.get("RESTART") or {}).get("failures", []):
        failed["feedback"] = compact_model_feedback(failed["feedback"])
    return instruction
