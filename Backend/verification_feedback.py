"""Small, actionable diagnostics; raw native logs stay in the saved report."""
from __future__ import annotations

import ast
import json
import re


def execution_failure(log, config=None, case_id=None, arguments=None):
    replay = parse_replay(log)
    log = "".join(line for line in log.splitlines(keepends=True) if not line.startswith("__HPC_REPLAY__ "))
    tool = "ASan" if "AddressSanitizer" in log else "UBSan" if "runtime error:" in log else None
    action = re.search(r"(READ|WRITE) of size (\d+)", log)
    issue = re.search(r"ERROR: AddressSanitizer: ([\w-]+)", log)
    address = re.search(r"on address (0x[0-9a-fA-F]+)", log)
    region = re.search(r"region \[(0x[0-9a-fA-F]+),(0x[0-9a-fA-F]+)\)", log)
    outside = False
    allocation_bytes, access_offset_bytes, overrun_bytes = None, None, None
    if action and address and region:
        pos, begin, end = int(address[1], 16), int(region[1], 16), int(region[2], 16)
        allocation_bytes, access_offset_bytes = end - begin, pos - begin
        overrun_bytes = int(action[2]) - max(0, min(pos + int(action[2]), end) - max(pos, begin))
        outside = pos < begin or pos + int(action[2]) > end
    kind = "out_of_bounds" if outside or issue and issue[1] in {"heap-buffer-overflow", "stack-buffer-overflow", "global-buffer-overflow"} else "undefined_behavior" if tool == "UBSan" else "sanitizer_failure" if tool else "execution_failure"
    intrinsic = re.search(r"(_mm\w+_[\w]+)\(", log)
    location = re.search(r"\b(candidate|original)\.cpp:(\d+)(?::(\d+))?", log)
    undefined = re.search(r"runtime error:\s*([^\r\n]+)", log)
    return {"kind": kind, "tool": tool, "config": config, "case_id": case_id,
            "arguments": arguments, "memory_action": action[1].lower() if action else None,
            "access_bytes": int(action[2]) if action else None,
            "allocation_bytes": allocation_bytes, "access_offset_bytes": access_offset_bytes, "overrun_bytes": overrun_bytes,
            "intrinsic": intrinsic[1] if intrinsic else None,
            "location": "candidate" if re.search(r"(?:transformed|candidate)::", log) else "original" if re.search(r"(?:original|baseline|baseline_check)::", log) else "unknown",
            "source_location": {"file": location[1] + ".cpp", "line": int(location[2]),
                                "column": int(location[3]) if location[3] else None} if location else None,
            "runtime_error": undefined[1][:1000] if undefined else None,
            "raw_log": log[:12000], "replay": replay}


def parse_replay(log):
    for line in reversed(log.splitlines()):
        if line.startswith("__HPC_REPLAY__ ") and len(line) <= 65536:
            try:
                value = json.loads(line[len("__HPC_REPLAY__ "):])
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("version") == "input_snapshot_v1":
                return value
    return None


def locate_difference(counterexample, replay):
    if not counterexample or not replay:
        return counterexample
    result = dict(counterexample)
    try:
        index = int(result["first_index"])
    except (KeyError, TypeError, ValueError):
        return result
    result["parameter_locations"] = [
        {"parameter": name, "index_from_pointer": index - pointer["offset_elements"]}
        for name, pointer in replay.get("pointers", {}).items()
        if pointer.get("buffer_id") == result.get("first_buffer")
        and isinstance(pointer.get("offset_elements"), int)]
    result["index_unit"] = "backing-buffer element; parameter indices may include padding"
    return result


def input_context(contract, arguments):
    """Decode legacy argument tuples; never invent unrecorded scalar/array data."""
    if not contract or not arguments:
        return None
    try:
        args = list(map(int, arguments))
    except (ValueError, TypeError):
        return None
    parameters, pointers, controls = {}, {}, {}
    if contract.get("kind") == "matrix_dot_update" and len(args) == 9 and contract.get("roles"):
        roles = contract["roles"]
        parameters = {roles[k]: str(value) for k, value in zip(("rows", "lda", "start", "n"), args)}
        parameters[roles["gamma"]] = None
        offset, alias, vector_offset = args[4], args[6], args[7]
        pointers = {roles["matrix"]: {"buffer_id": roles["matrix"], "offset_elements": offset},
            roles["vector"]: {"buffer_id": roles["matrix"] if alias else roles["vector"],
                "offset_elements": offset + (1 if alias == 2 else -1 if alias == 3 else 0) if alias else vector_offset}}
        controls = dict(zip(("matrix_offset", "profile", "alias", "vector_offset", "tight_allocation"), args[4:]))
    elif contract.get("size_parameter") and len(args) >= 3 and contract.get("pointers"):
        n, mode, profile = args[:3]
        parameters = {contract["size_parameter"]: str(n), **{name: None for _, name in contract.get("scalars", [])}}
        forward = mode == 4 or 201 <= mode <= 232
        backward = mode == 5 or 301 <= mode <= 332
        distance = mode - 300 if 301 <= mode <= 332 else mode - 200 if 201 <= mode <= 232 else 1
        offset = distance if backward else 1 if mode == 1 else mode - 100 if 102 <= mode <= 107 else 0
        first_type, first_name = contract["pointers"][0]
        for index, (dtype, name) in enumerate(contract["pointers"]):
            shared = index > 0 and dtype == first_type and (mode == 3 or forward or backward)
            pointers[name] = {"buffer_id": first_name if shared else name,
                             "offset_elements": offset + (distance if forward else -distance if backward else 0) if shared else offset}
        controls = {"verification_mode": mode, "branch_profile": profile}
        if len(args) >= 4:
            controls["data_seed"] = args[3]
    else:
        return None
    return {"parameters": parameters, "pointers": pointers, "harness_controls": controls,
            "provenance": "legacy harness arguments; null scalars and initial buffers were not recorded",
            "initial_buffers_recorded": False}


def annotated_case(case, contract):
    result = dict(case)
    context = case.get("replay") or input_context(contract, case.get("arguments"))
    if context:
        if not case.get("replay"):
            result["input"] = context
        result["counterexample"] = locate_difference(case.get("counterexample"), context)
    return result


def failure_details(feedback):
    if not feedback:
        return None
    if feedback.get("execution_failure"):
        return feedback["execution_failure"]
    error = feedback.get("error") or ""
    if feedback.get("failure_stage") != "sanitizer" and "AddressSanitizer" not in error and "runtime error:" not in error:
        return None
    arguments = None
    match = re.search(r"execution failed for args (\[[^\]]*\])", error)
    if match:
        try:
            arguments = ast.literal_eval(match[1])
        except (ValueError, SyntaxError):
            pass
    return execution_failure(error, arguments=arguments)


def repair_guidance(feedback, contract):
    failure = failure_details(feedback)
    if not failure and feedback and feedback.get("failure_stage") in {"correctness", "sanitizer_correctness"}:
        failure = {"kind": "output_mismatch", "stage": feedback["failure_stage"]}
    if not failure:
        return None
    diagnostic = {k: v for k, v in failure.items() if k != "raw_log" and v is not None}
    steps = ["Address the recorded failure and preserve the complete SOURCE semantics, signature, alias behavior and exact floating-point order."]
    if failure["kind"] == "out_of_bounds":
        steps.append("The reported memory access crosses an allocation boundary. Unaligned loads still require every accessed byte to be valid. Check full access width and tails against SOURCE bounds.")
    if failure["kind"] == "output_mismatch":
        diagnostic["failed_cases"] = [
            {"config": row.get("config"), **case}
            for row in [*feedback.get("sanitizers", []), *feedback.get("results", [])]
            for case in row.get("cases", []) if case.get("valid") is False][:2]
        steps.append("This is a numerical mismatch, not evidence of a memory violation. Review SOURCE dependencies, overlapping pointer views and evaluation order using the actual counterexample.")
    return {"diagnostic": diagnostic, "recommendations": steps}
