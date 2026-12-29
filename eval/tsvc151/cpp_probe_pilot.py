"""Five real TSVC tasks testing ordinary C++ probes; no old protocol is changed."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.experiment_context import build_brief
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import early_campaign
from eval.tsvc151 import experiment_agent as old
from eval.tsvc151.checked_plan import http_json, identity
from eval.tsvc151.early_request import request
from eval.tsvc151.model_call_ledger import CallLedger

VERSION = "cpp-body-hypothesis-pilot-v1"
CASES = ("s271", "s2712", "s273", "s116", "s314")
LIMITS = {"calls": 6, "candidates": 4, "experiments": 3, "seconds": 1800, "tokens": 60000}
SYSTEM = """Optimize the supplied C++17 TSVC2 function under its exact stated contract.
Do not change arithmetic order, signed-zero/NaN/Inf behavior, array bounds,
aliases, dependencies or observable effects. No fast-math, FMA, new restrict,
alignment promises, helpers, macros, pragmas, allocations, IO, threads or assembly.
Return ONE JSON action, without markdown fences. Actions:
{"action":"hypothesis","claim":"your concrete assumption about a chosen change",
 "original":"ordinary C++ body for your original subcomputation",
 "proposed":"ordinary C++ body for your changed subcomputation"}
{"action":"lookup","name":"intrinsic name"}
{"action":"candidate","code":"complete replacement target function with allowed includes"}
{"action":"finish","reason":"reason"}
You MUST execute a meaningful hypothesis before the first full candidate.
A lookup, rejected/non-executed probe or identical-body check does not satisfy this.
You choose the transformation, the assumption and the next correction or rejection.
Hypotheses compare two small REAL C++ function BODIES, not descriptions or pseudocode.
The tool supplies float* a,b,c,d,e,f, int n (40 or80), real_t=float and intrinsic headers.
These six test arrays are disjoint, tight, mutable arrays initialized to edge/mixed
values. Both bodies use the SAME initial state. It compares every resulting array.
Use real loops, if statements, local variables and AVX2 as needed; code must write
an observable array. For a scalar result, choose an output slot such as f[0] and
describe that observation. This is a small experimental fixture, NOT the full SOURCE
and NOT proof about all source aliases, iteration dependencies, sizes or return values.
Do not add a signature, includes, globals or return value to a probe BODY.
Optional inputs replay format: [{"n":40,"a":"00000000","b":["hex bits repeated40"]}].
Each supplied array is an exact n-element hex list or one hex fill; never Python math.
No source excerpt or evidence-reference schema is required. Explain results in an
optional explanation field. Full candidates still undergo all existing final gates.
Do not return the immutable environment. Allowed candidate includes:
immintrin.h,cstdint,cstddef,cstring. Do not claim test success is universal proof.
When a probe fails to compile, read the actual diagnostics and fix its real C++ body.
Do not keep retrying prose. Respect the visible remaining resources.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def hashes():
    return {
        **old.hashes(),
        **{
            "eval/tsvc151/" + name: digest(
                (ROOT / "eval/tsvc151" / name).read_text("utf-8")
            )
            for name in (
                "cpp_probe_pilot.py",
                "cpp_probe_tools.py",
                "cpp_probe_native.py",
                "early_request.py",
                "early_campaign.py",
                "early_tools.py",
                "early_native.py",
            )
        },
    }


def parse_action(text):
    if not isinstance(text, str) or len(text) > 100000:
        raise ValueError("Action exceeds bounded JSON scope")
    action = json.loads(text)
    fields = {
        "hypothesis": ("claim", "original", "proposed"),
        "lookup": ("name",),
        "candidate": ("code",),
        "finish": ("reason",),
    }
    if not isinstance(action, dict) or not isinstance(action.get("action"), str):
        raise ValueError("Return one JSON action object")
    if action["action"] not in fields:
        raise ValueError("Unknown action")
    for key in fields[action["action"]]:
        if not isinstance(action.get(key), str) or not action[key].strip():
            raise ValueError("Action requires nonempty " + key)
    # Benign explanatory/source-reference fields remain in the raw action for review.
    # Only known fields are passed to compiler tools; none select commands or flags.
    return action


def allowed_actions(protocol, counts, tested, remaining_calls):
    allowed = ["finish"]
    if remaining_calls < 1 or counts["candidates"] >= protocol["candidates"]:
        return allowed
    if tested:
        allowed.append("candidate")
    if counts["experiments"] < protocol["experiments"] and remaining_calls >= 2:
        allowed.append("hypothesis")
        if tested or remaining_calls >= 3:
            allowed.append("lookup")
    return allowed


def executed_probe(result):
    return (
        result.get("status") in {"counterexample", "no_counterexample"}
        and result.get("executed") is True
    )


def _rows(path):
    if not path.is_file():
        raise ValueError("Required historical ledger missing: " + str(path))
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY stage")]


def historical_counts():
    base = early_campaign.historical_counts()
    counts = dict(base["counts"])
    receipts = list(base["calls"])
    seen = {row["key"]: row["case"] for row in receipts}
    registry = ROOT / "work/cpp-probe-pilot-history.json"
    roots = set()
    registered_hashes = {}
    if registry.exists():
        for entry in read(registry)["pilots"]:
            folder = Path(entry["path"]).resolve()
            roots.add(folder)
            registered_hashes[folder] = entry["manifest_sha256"]
    roots.update(
        path.parent.resolve()
        for path in (ROOT / "work").rglob("pilot.json")
        if read(path).get("version") == VERSION
    )
    for folder in sorted(roots):
        if not folder.is_relative_to(ROOT):
            raise ValueError("Historical pilot outside workspace")
        manifest = folder / "pilot.json"
        if not manifest.is_file():
            raise ValueError("Registered historical pilot missing: " + str(folder))
        previous = read(manifest)
        if previous.get("version") != VERSION:
            raise ValueError("Unexpected historical pilot version")
        if previous.get("sha256") != identity(
            {k: v for k, v in previous.items() if k != "sha256"}
        ) or (
            folder in registered_hashes and identity(previous) != registered_hashes[folder]
        ):
            raise ValueError("Historical pilot manifest changed")
        for task in previous["tasks"]:
            arm = (folder / task["directory"]).resolve()
            if not arm.is_relative_to(folder) or not (arm / "protocol.json").is_file():
                raise ValueError("Required historical pilot protocol missing")
            protocol = read(arm / "protocol.json")
            if (
                protocol.get("version") != VERSION
                or protocol.get("case") != task["case"]
                or identity(protocol) != task["protocol_sha256"]
            ):
                raise ValueError("Historical pilot identity differs")
            if task["case"] not in counts:
                raise ValueError("Unexpected historical TSVC case")
            for row in _rows(arm / "calls.sqlite3"):
                key = "call:" + row["call_id"]
                if key in seen:
                    if seen[key] != task["case"]:
                        raise ValueError("Historical call belongs to another case")
                    continue
                seen[key] = task["case"]
                counts[task["case"]] += 1
                receipts.append(
                    {
                        "key": key,
                        "case": task["case"],
                        "artifact": str(arm / "calls.sqlite3"),
                    }
                )
    return {
        "counts": counts,
        "calls": receipts,
        "total_direct_calls": sum(counts.values()),
        "policy": "Actual reserved model call IDs, including uncertain dispatches; "
        "prior budgets are never reset.",
    }


def _prepare_case(output, case):
    row = next(row for row in catalog()["cases"] if row["id"] == case)
    source = (ROOT / row["source"]).read_text("utf-8")
    if digest(source) != row["source_sha256"]:
        raise ValueError("Pinned source changed: " + case)
    output.mkdir(parents=True)
    protocol = {
        "version": VERSION,
        "case": case,
        "source_sha256": digest(source),
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "model": old.MODEL,
        "model_path": old.MODEL_PATH,
        **LIMITS,
        "parameters": {
            "temperature": 0.6,
            "top_p": 0.95,
            "top_k": 20,
            "min_p": 0.0,
            "repeat_penalty": 1.0,
            "seed": 20261111,
            "max_tokens": 6144,
            "stream": False,
        },
        "system": SYSTEM,
        "scope": "Autonomous five-real-function interaction pilot, no guided solution",
    }
    (output / "source.cpp").write_bytes(source.encode())
    write_json(output / "protocol.json", protocol)
    for kind in ("calls", "tools"):
        CallLedger(
            output / (kind + ".sqlite3"), binding=identity(protocol), limit=LIMITS["calls"]
        )
    write_json(output / "state.json", {"status": "prepared"})
    return protocol


def prepare(output, budgets=None):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new output directory within the workspace")
    if budgets is None:
        budgets = http_json("http://127.0.0.1:8002/api/tsvc151")
    history = historical_counts()
    rows = {row["id"]: row for row in budgets["cases"]}
    budget_plan = []
    for case in CASES:
        row = rows[case]
        if row.get("budget_history_status") != "available":
            raise ValueError("Historical budget unavailable: " + case)
        remaining = row["remaining_requests"] - history["counts"][case]
        if remaining < LIMITS["calls"]:
            raise ValueError("Insufficient remaining historical budget: " + case)
        budget_plan.append(
            {
                "case": case,
                "ui_remaining": row["remaining_requests"],
                "direct_calls_carried": history["counts"][case],
                "effective_remaining": remaining,
                "reserved_for_pilot": LIMITS["calls"],
            }
        )
    output.mkdir(parents=True)
    write_json(output / "budgets-before.json", budgets)
    write_json(output / "historical-calls.json", history)
    tasks = []
    for case in CASES:
        protocol = _prepare_case(output / case, case)
        tasks.append(
            {"case": case, "directory": case, "protocol_sha256": identity(protocol)}
        )
    manifest = {
        "version": VERSION,
        "cases": list(CASES),
        "limits": LIMITS,
        "tasks": tasks,
        "budget_plan": budget_plan,
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "success_criterion": "At least four of five reach a full candidate check "
        "after a model-selected executed probe within six calls; "
        "hypothesis relevance and use need separate root review.",
        "no_prior_solutions": True,
        "no_guided_target_hypotheses": True,
    }
    manifest["sha256"] = identity(manifest)
    write_json(output / "pilot.json", manifest)
    # Separate from early-study-history: the manifest schema must not be confused.
    registry = ROOT / "work/cpp-probe-pilot-history.json"
    stored = read(registry) if registry.exists() else {"version": 1, "pilots": []}
    entries = {entry["path"]: entry for entry in stored["pilots"]}
    entries[str(output)] = {"path": str(output), "manifest_sha256": identity(manifest)}
    stored["pilots"] = [entries[key] for key in sorted(entries)]
    write_json(registry, stored)
    write_json(output / "state.json", {"status": "prepared", "cases": len(CASES)})
    return manifest


def dispatch(output, action, reply, protocol, source, timeout):
    from eval.tsvc151.cpp_probe_tools import CppProbeTools

    if action["action"] == "candidate":
        return old.check_candidate(output, source, action, reply, protocol, timeout=timeout)
    tools = CppProbeTools(output, timeout=min(timeout, 120))
    if action["action"] == "lookup":
        return tools.lookup(action["name"])
    return tools.hypothesis(
        {
            key: action[key]
            for key in ("claim", "original", "proposed", "inputs")
            if key in action
        }
    )


_BIT_LABELS = {
    "00000000": "+0",
    "80000000": "-0",
    "3f800000": "+1",
    "bf800000": "-1",
}


def _bit_label(value):
    """Display known bit patterns only; never evaluate floating point in Python."""
    if not isinstance(value, str):
        return None
    bits = value.lower().removeprefix("0x")
    if not re.fullmatch(r"[0-9a-f]{1,8}", bits):
        return None
    return _BIT_LABELS.get(bits.zfill(8))


def _input_state(state):
    """The native tool already expands one hex fill into exactly n identical bits."""
    copied = {key: _feedback_copy(value) for key, value in state.items()}
    if type(state.get("n")) is not int or state["n"] not in (40, 80):
        return copied
    for name in "abcdef":
        values = state.get(name)
        if (
            isinstance(values, list)
            and len(values) == state["n"]
            and isinstance(values[0], str)
            and re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,8}", values[0])
            and all(value == values[0] for value in values)
        ):
            copied[name] = values[0]
    return copied


def _feedback_copy(value):
    if isinstance(value, list):
        return [_feedback_copy(item) for item in value]
    if not isinstance(value, dict):
        return value
    copied = {key: _feedback_copy(item) for key, item in value.items()}
    if isinstance(value.get("inputs"), list):
        copied["inputs"] = [
            _input_state(state) if isinstance(state, dict) else _feedback_copy(state)
            for state in value["inputs"]
        ]
        displays = []
        for state in copied["inputs"]:
            if not isinstance(state, dict) or "n" not in state:
                continue
            display = {"n": state["n"]}
            for name in "abcdef":
                label = _bit_label(state.get(name))
                if label is not None:
                    display[name] = label
            if len(display) > 1:
                displays.append(display)
        if displays:
            copied["inputs_display"] = displays
    for field in ("expected", "actual"):
        label = _bit_label(value.get(field + "_bits"))
        if label is not None:
            copied[field + "_display"] = label
    return copied


def feedback_result(result):
    # Raw reports retain stdout/stderr and timing/assembly detail. The model receives
    # complete replay data and diagnostics: only exact constant arrays are encoded.
    selected = {
        k: v for k, v in result.items() if k not in {"timings", "emission", "binding"}
    }
    if "reports" in selected:
        selected["reports"] = [
            {k: v for k, v in report.items() if k not in {"output", "stderr"}}
            for report in result["reports"]
        ]
    return _feedback_copy(selected)


def run_case(output):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Output outside workspace")
    with old.lock(output):
        protocol, state = read(output / "protocol.json"), read(output / "state.json")
        source = (output / "source.cpp").read_text("utf-8")
        if (
            protocol["version"] != VERSION
            or protocol["helpers"] != hashes()
            or protocol["implementation"] != implementation_hash()
            or protocol["source_sha256"] != digest(source)
        ):
            raise ValueError("Frozen source or implementation changed")
        if state["status"] == "finished":
            old.terminal_receipt(output, verify=True)
            return state
        if any(not (output / (name + ".sqlite3")).is_file() for name in ("calls", "tools")):
            raise RuntimeError("Dispatch history missing; budget cannot be reset")
        if (output / "STOP").exists():
            raise RuntimeError("STOP present")
        state.setdefault("started_at", time.time())
        state["status"] = "running"
        write_json(output / "state.json", state)
        ledger = CallLedger(
            output / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        tools = CallLedger(
            output / "tools.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        try:
            baseline_path = output / "baseline-result.json"
            if baseline_path.exists():
                baseline = read(baseline_path)
            else:
                marker = output / "baseline-reserved.json"
                if marker.exists():
                    raise RuntimeError("Partial baseline cannot silently rerun")
                left = protocol["seconds"] - (time.time() - state["started_at"])
                if left < 20:
                    raise RuntimeError("No baseline time remaining")
                write_json(marker, {"reserved_at": time.time()})
                baseline = old.native(output, baseline=True, timeout=min(1200, left))
            if not baseline["passed"] or baseline.get("source_sha256") != digest(source):
                raise RuntimeError(
                    "Source/source baseline failed or source binding differs"
                )
            report = output / "baseline/cases" / (protocol["case"] + ".json")
            brief = build_brief(
                source,
                baseline=read(output / "source-measurement.json"),
                compiler_reports=read(report) if report.exists() else None,
            )
            write_json(output / "brief.json", brief)
            task = {
                **brief["base"],
                "facts": brief["facts"],
                "target_function": protocol["case"],
                "limits": {key: protocol[key] for key in LIMITS},
            }
            messages = [
                {"role": "system", "content": protocol["system"]},
                {"role": "user", "content": json.dumps(task)},
            ]
            counts = {"candidates": 0, "experiments": 0}
            used_tokens, tested, results = 0, [], []
            for turn in range(protocol["calls"]):
                stage = f"turn-{turn:03d}"
                cached = any(row["stage"] == stage for row in ledger.rows())
                left = protocol["seconds"] - (time.time() - state["started_at"])
                available = allowed_actions(
                    protocol, counts, bool(tested), protocol["calls"] - turn
                )
                if not cached and (
                    left < 20 or (output / "STOP").exists() or available == ["finish"]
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
                tokens = reply.get("usage", {}).get("total_tokens")
                if type(tokens) is not int or tokens < 0:
                    raise RuntimeError("Missing token accounting")
                used_tokens += tokens
                choice = reply["choices"][0]
                text = choice["message"].get("content") or ""
                messages.append({"role": "assistant", "content": text})
                action, kind, dispatched = None, "invalid", False
                try:
                    if choice["finish_reason"] != "stop":
                        raise ValueError("Truncated output")
                    action = parse_action(text)
                    kind = action["action"]
                    if kind not in available:
                        raise ValueError(
                            "Actual nontrivial probe required before candidate"
                            if kind == "candidate" and not tested
                            else "Action budget exhausted"
                        )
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
                            left = protocol["seconds"] - (time.time() - state["started_at"])
                            if left < 20:
                                result = {
                                    "status": "insufficient_time_for_action",
                                    "executed": False,
                                }
                            else:
                                ticket = tools.reserve(stage, payload)
                                state["phase"] = kind
                                write_json(output / "state.json", state)
                                started = time.monotonic()
                                try:
                                    result = dispatch(
                                        output / stage,
                                        action,
                                        reply,
                                        protocol,
                                        source,
                                        min(1200, left),
                                    )
                                except ValueError as error:
                                    result = {
                                        "status": "invalid_tool_request",
                                        "error": str(error),
                                        "executed": False,
                                    }
                                tools.finish(
                                    ticket,
                                    status="success",
                                    response=result,
                                    seconds=time.monotonic() - started,
                                )
                                dispatched = True
                        else:
                            dispatched = True
                        if kind == "hypothesis" and executed_probe(result):
                            tested.append(turn)
                results.append(
                    {
                        "turn": turn,
                        "action": kind,
                        "request": action,
                        "result": result,
                        "dispatched": dispatched,
                        "prior_experiment_turns": list(tested),
                    }
                )
                write_json(output / "results.json", results)
                feedback = {
                    "turn": turn,
                    "result": feedback_result(result),
                    "executed_hypothesis_turns": tested,
                    "remaining": {
                        **{key: protocol[key] - count for key, count in counts.items()},
                        "model_calls": protocol["calls"] - turn - 1,
                        "tokens": protocol["tokens"] - used_tokens,
                        "seconds": max(
                            0, protocol["seconds"] - (time.time() - state["started_at"])
                        ),
                    },
                    "allowed_next_actions": allowed_actions(
                        protocol, counts, bool(tested), protocol["calls"] - turn - 1
                    ),
                }
                path = output / (stage + "-feedback.json")
                if path.exists():
                    saved = read(path)
                    expected = json.loads(json.dumps(feedback))
                    expected["remaining"]["seconds"] = saved["remaining"]["seconds"]
                    if expected != saved:
                        raise ValueError("Saved feedback differs from dispatched evidence")
                    feedback = saved
                else:
                    write_json(path, feedback)
                messages.append({"role": "user", "content": json.dumps(feedback)})
                if result.get("accepted") or kind == "finish":
                    break
            dispatched_rows = tools.rows()
            state.update(
                status="finished",
                tokens=used_tokens,
                **counts,
                model_calls=len(ledger.rows()),
                executed_hypotheses=len(tested),
                reached_full_candidate=any(
                    row["request"]["action"]["action"] == "candidate"
                    for row in dispatched_rows
                ),
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(status="needs_attention", error=str(error))
            write_json(output / "state.json", state)
            raise
        write_json(output / "state.json", state)
        old.terminal_receipt(output)
        return state


def load_pilot(output):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Pilot outside workspace")
    manifest = read(output / "pilot.json")
    if (
        manifest.get("version") != VERSION
        or manifest.get("cases") != list(CASES)
        or manifest.get("helpers") != hashes()
        or manifest.get("implementation") != implementation_hash()
        or manifest.get("sha256")
        != identity({k: v for k, v in manifest.items() if k != "sha256"})
    ):
        raise ValueError("Frozen pilot changed")
    if [t["case"] for t in manifest["tasks"]] != list(CASES):
        raise ValueError("Pilot case order changed")
    return manifest


def aggregate(output):
    output = Path(output).resolve()
    manifest = read(output / "pilot.json")
    rows = []
    for task in manifest["tasks"]:
        folder = output / task["directory"]
        state = read(folder / "state.json")
        calls = _rows(folder / "calls.sqlite3")
        tools = _rows(folder / "tools.sqlite3")
        results = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        candidate_results = [
            json.loads(row["response"])
            for row in tools
            if json.loads(row["request"])["action"]["action"] == "candidate"
            and row.get("response")
        ]
        full = [
            r
            for r in candidate_results
            if r.get("public_passed") and r.get("closed_passed")
        ]
        errors = Counter(r["result"].get("status", "unknown") for r in results)
        row = {
            "case": task["case"],
            "state": state["status"],
            "model_calls": len(calls),
            "tokens": sum(
                json.loads(r["response"]).get("usage", {}).get("total_tokens", 0)
                for r in calls
                if r.get("response")
            ),
            "unknown_usage_calls": sum(not r.get("response") for r in calls),
            "candidate_checks": sum(
                json.loads(r["request"])["action"]["action"] == "candidate" for r in tools
            ),
            "executed_hypotheses": sum(
                executed_probe(json.loads(r["response"]))
                for r in tools
                if r.get("response")
                and json.loads(r["request"])["action"]["action"] == "hypothesis"
            ),
            "correct": bool(full),
            "simd": any(r.get("substantive_simd") for r in full),
            "speed": any(r.get("speed", {}).get("status") == "confirmed" for r in full),
            "accepted": any(r.get("accepted") for r in full),
            "seconds": state.get("seconds", 0),
            "result_statuses": dict(errors),
        }
        rows.append(row)
    reached = sum(r["candidate_checks"] > 0 and r["executed_hypotheses"] > 0 for r in rows)
    finished = sum(r["state"] == "finished" for r in rows)
    return {
        "version": VERSION,
        "cases": rows,
        "finished": finished,
        "reached_full_candidate_after_probe": reached,
        "mechanical_gate_passed": finished == len(CASES) and reached >= 4,
        "semantic_hypothesis_review": "required before any larger launch",
        "total_model_calls": sum(r["model_calls"] for r in rows),
        "total_tokens": sum(r["tokens"] for r in rows),
        "scope": "Five real tasks without worked solutions or guided hypotheses; "
        "readiness is distinct from acceleration.",
    }


def run(output):
    output = Path(output).resolve()
    manifest = load_pilot(output)
    with old.lock(output):
        for task in manifest["tasks"]:
            if (output / "STOP").exists():
                break
            folder = output / task["directory"]
            if identity(read(folder / "protocol.json")) != task["protocol_sha256"]:
                raise ValueError("Frozen case changed")
            write_json(
                output / "state.json",
                {"status": "running", **task, "updated_at": time.time()},
            )
            try:
                run_case(folder)
            except Exception as error:
                write_json(
                    output / "state.json",
                    {"status": "needs_attention", **task, "error": str(error)},
                )
                raise
            write_json(output / "report.json", aggregate(output))
        write_json(
            output / "state.json",
            {
                "status": "stopped" if (output / "STOP").exists() else "finished",
                "updated_at": time.time(),
            },
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        run(args.output)
    if args.report:
        print(json.dumps(aggregate(args.output)), flush=True)
