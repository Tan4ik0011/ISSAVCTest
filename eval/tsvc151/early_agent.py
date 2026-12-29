"""Independent organised early-hypothesis experiment (not the frozen free-tools study)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.experiment_context import build_brief
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import experiment_agent as old
from eval.tsvc151.checked_plan import identity
from eval.tsvc151.early_request import request
from eval.tsvc151.model_call_ledger import CallLedger

VERSION = "organised-early-hypothesis-v1"
SYSTEM = (
    old.SYSTEM
    + """
This study tests organised early checking, NOT unrestricted tool selection.
Read the remaining resources. Do not propose a candidate when no checks remain.
Return one strict JSON object without markdown fences. A/B actions:
{"action":"candidate","code":"complete replacement function"}
{"action":"finish","reason":"reason"}
"""
)
TOOL_RULES = """
C actions also include {"action":"lookup","name":"intrinsic name"} and
{"action":"hypothesis","target_excerpt":"literal excerpt of SOURCE being changed",
 "claim":"specific assumption about your chosen transformation",
 "kind":"scalar or simd","dtype":"float or double",
 "original":"expression or SIMD body","proposed":"expression or SIMD body"}.
Optional inputs: [{"x":["hex input bits"],"y":["hex input bits"],"z":["hex input bits"]}].
Scalar uses x,y,z scalars; SIMD uses x,y,z arrays (8float or4double), and out array.
SIMD: bounded straight-line intrinsic declarations, expressions and store to out.
No loops, branches, pointers outside these arrays, helpers, C++ casts or includes.
SIMD _mm256_cast* intrinsics are allowed; SIMD inputs must list every lane.
Scalar inputs accept {"x":"00000000"} or {"x":["00000000"]} (one value).
Before your FIRST candidate you MUST choose and actually run a relevant hypothesis.
A lookup, malformed experiment or unsupported experiment does not satisfy this.
A counterexample means revise/reject your assumption; no counterexample is NOT proof.
You choose the transformation, hypothesis and subsequent correction. If unsupported,
reformulate within the tool's scope or finish; inability to check is recorded explicitly.
C candidate fields additionally REQUIRED:
"evidence":[hypothesis turn numbers], "revision":"how findings affect this code".
Evidence may also use objects with integer turn_number and optional explanatory
strings hypothesis_claim/result/impact. These references are validated either way.
For a counterexample, explicitly explain the correction or rejection of that assumption.
These text links are an audit trail, not automatically verified equivalence.
SIMD identity example for FORMAT ONLY (unrelated to the SOURCE transformation):
{"action":"hypothesis","target_excerpt":"copy a literal SOURCE excerpt here",
"claim":"format demonstration only; identity of an input vector",
"kind":"simd","dtype":"float",
"original":"__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out,v);",
"proposed":"__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out,v);"}
An expression like _mm256_sub_ps(v,zero) alone is NOT a body: v must be declared
and out must be written. The runtime cannot guess undeclared variables for you.
"""


def hashes():
    names = [
        "early_agent.py",
        "early_tools.py",
        "early_native.py",
        "early_calibration.py",
        "early_calibration_native.py",
        "early_request.py",
    ]
    return {
        **old.hashes(),
        **{
            "eval/tsvc151/" + name: digest(
                (ROOT / "eval/tsvc151" / name).read_text("utf-8")
            )
            for name in names
        },
    }


def prepare(
    output,
    case,
    mode,
    *,
    seed,
    calls=6,
    candidates=4,
    experiments=3,
    seconds=1800,
    tokens=60000,
    calibration=None,
):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new output directory within the workspace")
    if mode not in "ABC" or len(mode) != 1 or calls < 1 or candidates < 1:
        raise ValueError("Invalid mode or limits")
    if experiments < 1 or seconds < 1 or tokens < 6144:
        raise ValueError("Invalid experiment/time/token limits")
    if calibration is None:
        row = next(r for r in catalog()["cases"] if r["id"] == case)
        source = (ROOT / row["source"]).read_text("utf-8")
        if digest(source) != row["source_sha256"]:
            raise ValueError("Pinned source changed")
    else:
        source = calibration["source"]
    output.mkdir(parents=True)
    protocol = {
        "version": VERSION,
        "case": case,
        "mode": mode,
        "source_sha256": digest(source),
        "model": old.MODEL,
        "model_path": old.MODEL_PATH,
        "implementation": implementation_hash(),
        "helpers": hashes(),
        "calls": calls,
        "candidates": candidates,
        "experiments": experiments,
        "seconds": seconds,
        "tokens": tokens,
        "calibration": calibration,
        "parameters": {
            "temperature": 0.6,
            "top_p": 0.95,
            "top_k": 20,
            "min_p": 0.0,
            "repeat_penalty": 1.0,
            "seed": seed,
            "max_tokens": 6144,
            "stream": False,
        },
        "system": SYSTEM + (TOOL_RULES if mode == "C" else ""),
        "method": "Mandatory model-selected early hypothesis; semantic relevance audited",
    }
    (output / "source.cpp").write_bytes(source.encode())
    write_json(output / "protocol.json", protocol)
    for kind in ("calls", "tools"):
        CallLedger(output / (kind + ".sqlite3"), binding=identity(protocol), limit=calls)
    write_json(output / "state.json", {"status": "prepared"})
    return protocol


def parse_action(text, mode):
    if len(text) > 100000:
        raise ValueError("Action too long")
    action = json.loads(text)
    if not isinstance(action, dict):
        raise ValueError("Expected one JSON object")
    kind = action.get("action")
    required = {"finish": {"action", "reason"}, "candidate": {"action", "code"}}
    optional = set()
    if mode == "C":
        required["candidate"] |= {"evidence", "revision"}
        required.update(
            lookup={"action", "name"},
            hypothesis={
                "action",
                "target_excerpt",
                "claim",
                "kind",
                "dtype",
                "original",
                "proposed",
            },
        )
        if kind == "hypothesis":
            optional = {"inputs"}
    if (
        kind not in required
        or not required[kind] <= set(action) <= required[kind] | optional
    ):
        raise ValueError("Invalid action schema or action unavailable in this mode")
    for key, value in action.items():
        if key not in {"inputs", "evidence"} and (
            not isinstance(value, str) or not value.strip()
        ):
            raise ValueError("Action text fields must be nonempty strings")
    if kind == "candidate" and mode == "C":
        refs = action["evidence"]
        if isinstance(refs, list) and refs and all(isinstance(ref, dict) for ref in refs):
            for ref in refs:
                if not {"turn_number"} <= set(ref) <= {
                    "turn_number",
                    "hypothesis_claim",
                    "result",
                    "impact",
                } or any(
                    not isinstance(v, str) or len(v) > 2000
                    for k, v in ref.items()
                    if k != "turn_number"
                ):
                    raise ValueError(
                        "Evidence objects require turn_number and bounded text"
                    )
            action["evidence_details"] = refs
            action["evidence"] = refs = [ref["turn_number"] for ref in refs]
        if (
            not isinstance(refs, list)
            or not refs
            or len(refs) > 3
            or any(type(i) is not int or i < 0 for i in refs)
        ):
            raise ValueError("Candidate requires hypothesis turn references")
    return action


def useful_actions(protocol, counts, tested, remaining_calls=None):
    result = ["finish"]
    if remaining_calls is None:
        remaining_calls = protocol["calls"]
    if remaining_calls <= 0:
        return result
    if counts["candidates"] >= protocol["candidates"]:
        return result
    if counts["candidates"] < protocol["candidates"] and (
        protocol["mode"] != "C" or tested
    ):
        result.append("candidate")
    if (
        protocol["mode"] == "C"
        and counts["experiments"] < protocol["experiments"]
        and remaining_calls >= 2
    ):
        result.append("hypothesis")
        if tested or remaining_calls >= 3:
            result.append("lookup")
    return result


def bounded_feedback(result):
    if result.get("status") in {
        "found",
        "counterexample",
        "no_counterexample",
        "compile_failed",
        "experiment_failed",
    }:
        compact = {k: v for k, v in result.items() if k != "reports"}
        reports = []
        for report in result.get("reports", []):
            row = {
                k: v
                for k, v in report.items()
                if k
                not in {"output", "stderr", "availability_probe", "entries", "diagnostics"}
            }
            if report.get("diagnostics"):
                row["diagnostics"] = report["diagnostics"][:2400]
            if "entries" in report:
                row["entries"] = [
                    {k: v for k, v in entry.items() if k != "header_sha256"}
                    for entry in report["entries"]
                ]
            probe = report.get("availability_probe")
            if probe:
                row["availability_diagnostic"] = probe.get("diagnostics", "")[:1800]
            reports.append(row)
        compact["reports"] = reports
        result = compact
    # Keep counterexamples intact; large raw compiler details remain as artifacts.
    if len(json.dumps(result)) < 22000:
        return result
    slim = {k: v for k, v in result.items() if k not in {"timings", "emission", "binding"}}
    if len(json.dumps(slim)) > 22000:
        slim = {k: v for k, v in slim.items() if k != "reports"}
        slim["reports_omitted"] = (
            "Raw diagnostics in artifact; counterexample retained below"
        )
        slim["counterexamples"] = [
            r.get("counterexample") or r.get("counterexample_bits")
            for r in result.get("reports", [])
        ]
    return slim


def calibration_missing(results):
    lookup = any(
        r["action"] == "lookup" and r["result"].get("availability") == "unavailable"
        for r in results
    )
    scalar = any(
        r["action"] == "hypothesis"
        and r["request"].get("kind") == "scalar"
        and r["result"].get("status") == "counterexample"
        for r in results
        if r["request"]
    )
    simd = any(
        r["action"] == "hypothesis"
        and r["request"].get("kind") == "simd"
        and r["result"].get("status") in {"counterexample", "no_counterexample"}
        and r["result"].get("explicit_input_count", 0) > 0
        for r in results
        if r["request"]
    )
    return [
        name
        for name, passed in (
            ("lookup target availability", lookup),
            ("scalar counterexample", scalar),
            ("SIMD experiment with explicit replay", simd),
        )
        if not passed
    ]


def native_calibration(output, *, baseline, timeout):
    from eval.tsvc151.early_calibration import native

    return native(output, baseline=baseline, timeout=timeout)


def dispatch(output, action, reply, protocol, source, timeout):
    from eval.tsvc151.early_tools import EarlyTools

    kind = action["action"]
    if kind == "candidate":
        if protocol["calibration"]:
            output.mkdir(parents=True, exist_ok=True)
            (output / "source.cpp").write_bytes(source.encode())
            write_json(
                output / "reply.json",
                {
                    "raw_response": action["code"],
                    "usage": reply.get("usage", {}),
                    "finish_reason": "stop",
                    "reasoning_content": None,
                },
            )
            return native_calibration(output, baseline=False, timeout=timeout)
        return old.check_candidate(output, source, action, reply, protocol, timeout=timeout)
    tool = EarlyTools(output, timeout=min(120, timeout))
    if kind == "lookup":
        return tool.lookup(action["name"])
    return tool.hypothesis(
        {k: v for k, v in action.items() if k not in {"action", "target_excerpt"}}
    )


def run(output):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Output outside workspace")
    with old.lock(output):
        protocol, state = (
            old.read(output / "protocol.json"),
            old.read(output / "state.json"),
        )
        source = (output / "source.cpp").read_text("utf-8")
        if (
            protocol["version"] != VERSION
            or protocol["helpers"] != hashes()
            or protocol["implementation"] != implementation_hash()
            or protocol["source_sha256"] != digest(source)
        ):
            raise ValueError("Frozen implementation/source changed")
        if state["status"] == "finished":
            old.terminal_receipt(output, verify=True)
            return state
        if any(not (output / (k + ".sqlite3")).is_file() for k in ("calls", "tools")):
            raise RuntimeError("Dispatch history missing; budget cannot be reset")
        if (output / "STOP").exists():
            raise RuntimeError("STOP present")
        state.setdefault("started_at", time.time())
        state.update(status="running")
        write_json(output / "state.json", state)
        ledger = CallLedger(
            output / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        tools = CallLedger(
            output / "tools.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        try:
            basefile = output / "baseline-result.json"
            if basefile.exists():
                base = old.read(basefile)
            else:
                marker = output / "baseline-reserved.json"
                if marker.exists():
                    raise RuntimeError("Unfinished baseline cannot silently rerun")
                remaining = protocol["seconds"] - (time.time() - state["started_at"])
                if remaining < 20:
                    raise RuntimeError("No baseline time left")
                write_json(marker, {"reserved_at": time.time()})
                baseline = native_calibration if protocol["calibration"] else old.native
                base = baseline(output, baseline=True, timeout=min(1200, remaining))
            if not base["passed"]:
                raise RuntimeError("Source/source baseline failed")
            measured = old.read(output / "source-measurement.json")
            reportpath = output / "baseline/cases" / (protocol["case"] + ".json")
            report = old.read(reportpath) if reportpath.exists() else None
            brief = build_brief(source, baseline=measured, compiler_reports=report)
            # Source timing units travel with each fact, not just raw logs.
            brief["facts"]["measurements"]["unit"] = measured.get("unit", "microseconds")
            write_json(output / "brief.json", brief)
            task = dict(brief["base"])
            if protocol["mode"] != "A":
                task["facts"] = brief["facts"]
            task["limits"] = {
                k: protocol[k]
                for k in ("calls", "experiments", "candidates", "seconds", "tokens")
            }
            if protocol["calibration"]:
                task["calibration_instructions"] = protocol["calibration"]["instructions"]
                from eval.tsvc151.early_calibration import next_instruction

                task.pop("facts", None)
                task["current_step"] = next_instruction([])
            messages = [
                {"role": "system", "content": protocol["system"]},
                {"role": "user", "content": json.dumps(task)},
            ]
            used_tokens = 0
            counts = {"experiments": 0, "candidates": 0}
            tested, results = {}, []
            for turn in range(protocol["calls"]):
                stage = f"turn-{turn:03d}"
                cached = any(r["stage"] == stage for r in ledger.rows())
                remaining = protocol["seconds"] - (time.time() - state["started_at"])
                available = useful_actions(
                    protocol, counts, bool(tested), protocol["calls"] - turn
                )
                if (
                    protocol["calibration"]
                    and calibration_missing(results)
                    and "candidate" in available
                ):
                    available.remove("candidate")
                if not cached and (
                    remaining < 20 or (output / "STOP").exists() or available == ["finish"]
                ):
                    state["stop_reason"] = (
                        "no_useful_actions" if available == ["finish"] else "time_or_stop"
                    )
                    break
                state.update(turn=turn, phase="model", tokens=used_tokens)
                write_json(output / "state.json", state)
                try:
                    reply = request(
                        messages,
                        protocol,
                        ledger,
                        stage,
                        used_tokens,
                        state["started_at"] + protocol["seconds"],
                    )
                except ValueError as error:
                    if "budget exhausted" not in str(error):
                        raise
                    state["stop_reason"] = str(error)
                    break
                usage = reply.get("usage", {}).get("total_tokens")
                if type(usage) is not int or usage < 0:
                    raise RuntimeError("Missing token accounting")
                used_tokens += usage
                choice = reply["choices"][0]
                text = choice["message"].get("content") or ""
                messages.append({"role": "assistant", "content": text})
                kind, action = "invalid", None
                try:
                    if choice["finish_reason"] != "stop":
                        raise ValueError("Truncated model output")
                    action = parse_action(text, protocol["mode"])
                    kind = action["action"]
                    if kind not in available:
                        raise ValueError(
                            "Early experiment required"
                            if kind == "candidate" and not tested
                            else "Action budget exhausted"
                        )
                    if (
                        kind == "candidate"
                        and protocol["mode"] == "C"
                        and any(ref not in tested for ref in action["evidence"])
                    ):
                        raise ValueError("Evidence must refer to completed experiments")
                    if kind == "hypothesis" and action["target_excerpt"] not in source:
                        raise ValueError("Target excerpt must occur literally in SOURCE")
                except (ValueError, TypeError) as error:
                    result = {"status": "invalid_action", "error": str(error)}
                else:
                    if kind == "finish":
                        result = {"status": "model_finished", "reason": action["reason"]}
                    else:
                        resource = "candidates" if kind == "candidate" else "experiments"
                        counts[resource] += 1
                        payload = {"action": action, "reply_sha256": identity(reply)}
                        result = tools.success(stage, payload)
                        if result is None:
                            remaining = protocol["seconds"] - (
                                time.time() - state["started_at"]
                            )
                            if remaining < 20:
                                result = {"status": "insufficient_time_for_action"}
                            else:
                                ticket = tools.reserve(stage, payload)
                                state["phase"] = kind
                                write_json(output / "state.json", state)
                                try:
                                    result = dispatch(
                                        output / stage,
                                        action,
                                        reply,
                                        protocol,
                                        source,
                                        min(1200, remaining),
                                    )
                                except ValueError as error:
                                    result = {
                                        "status": "invalid_tool_request",
                                        "error": str(error),
                                    }
                                tools.finish(ticket, status="success", response=result)
                        if kind == "hypothesis" and result.get("status") in {
                            "counterexample",
                            "no_counterexample",
                        }:
                            tested[turn] = result
                record = {"turn": turn, "action": kind, "request": action, "result": result}
                if kind == "candidate" and protocol["mode"] == "C" and action:
                    record["experiment_links"] = [
                        {
                            "turn": ref,
                            "status": tested[ref]["status"],
                            "revision": action["revision"],
                            "code_sha256": digest(action["code"]),
                            "relevance": "requires semantic review",
                        }
                        for ref in action["evidence"]
                        if ref in tested
                    ]
                results.append(record)
                write_json(output / "results.json", results)
                feedback = {
                    "turn": turn,
                    "result": bounded_feedback(result),
                    "early_experiment_completed": bool(tested),
                    "remaining": {
                        **{k: protocol[k] - v for k, v in counts.items()},
                        "model_calls": protocol["calls"] - turn - 1,
                        "tokens": protocol["tokens"] - used_tokens,
                        "seconds": max(
                            0, protocol["seconds"] - (time.time() - state["started_at"])
                        ),
                    },
                    "allowed_next_actions": useful_actions(
                        protocol, counts, bool(tested), protocol["calls"] - turn - 1
                    ),
                }
                if protocol["calibration"]:
                    feedback["calibration_still_required"] = calibration_missing(results)
                    feedback["current_step"] = next_instruction(results)
                feedback_path = output / (stage + "-feedback.json")
                if feedback_path.exists():
                    saved = old.read(feedback_path)
                    # Elapsed wall time cannot be recomputed inside an old model payload.
                    expected = json.loads(json.dumps(feedback))
                    expected["remaining"]["seconds"] = saved["remaining"]["seconds"]
                    if expected != saved:
                        raise ValueError("Saved feedback differs from dispatched evidence")
                    feedback = saved
                else:
                    write_json(feedback_path, feedback)
                messages.append({"role": "user", "content": json.dumps(feedback)})
                if (
                    result.get("accepted")
                    or kind == "finish"
                    or (protocol["calibration"] and result.get("validation_passed"))
                ):
                    break
            state.update(
                status="finished",
                tokens=used_tokens,
                **counts,
                model_calls=len(ledger.rows()),
                completed_experiments=len(tested),
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(status="needs_attention", error=str(error))
            write_json(output / "state.json", state)
            raise
        write_json(output / "state.json", state)
        old.terminal_receipt(output)
        return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=old.COHORT, default="s271")
    parser.add_argument("--mode", choices=list("ABC"), default="C")
    parser.add_argument("--seed", type=int, default=20261111)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output, args.case, args.mode, seed=args.seed)
    if args.run:
        print(json.dumps(run(args.output)), flush=True)
