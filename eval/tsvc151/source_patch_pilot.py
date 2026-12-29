"""Separate source-bound interaction pilot; historical protocols stay unchanged."""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.experiment_context import build_brief
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import experiment_agent as old
from eval.tsvc151.checked_plan import http_json, identity
from eval.tsvc151.cpp_probe_pilot import historical_counts as base_history
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.source_request import build_messages, request

VERSION = "tsvc-source-patch-pilot-v1"
CASES = ("s124", "s128")  # Interaction development, outside the fixed 30-case cohort.
LIMITS = {"calls": 6, "candidates": 4, "experiments": 3, "seconds": 1800, "tokens": 60000}
SYSTEM = """Optimize the supplied C++17 TSVC function under its exact stated contract.
Choose your own transformation and the assumption you want to test. The trusted
SOURCE is fixed; you cannot provide or replace the original side of an experiment.
Return ONE JSON action without markdown fences:
{"action":"hypothesis","claim":"concrete assumption","region_id":"from source_regions",
 "replacement":"replacement C++ for that region","headers":["immintrin.h"]}
{"action":"lookup","name":"intrinsic name"}
{"action":"candidate","patch_id":"an eligible tested patch identifier"}
{"action":"finish","reason":"reason"}
Hypotheses splice your replacement into the ACTUAL source frame, then compare it
with the pinned SOURCE. There are no probe-only arrays, signatures or output slots.
Keep source return values, tsvc_observed_scalar, pointer effects and dependencies.
For a compound-body region the replacement includes its braces. A loop/if region
is replaced by a complete statement. Keep all other statements in their real scope.
Allowed optional headers: immintrin.h,cstdint,cstddef,cstring. Do not put includes
inside replacement text. No helpers, globals, macros, pragmas, allocation, IO,
threads, assembly, FMA, fast-math, restrict or new alignment promises.
Optional hypothesis inputs add exact states to standard boundary tests:
[{"n":40,"arrays":{"a":"80000000","b":"00000000","c":"3f800000"}}].
Use only real source arrays a,b,c,d,e,x; each value is hex float32 bits as one fill
or exactly n elements. n must meet the supplied SOURCE contract. Replay metadata
also permits offset,seed,profile,index_pattern. Read actual counterexample and
compiler diagnostics, not just status. A passing finite probe is NOT a proof.
Before a full candidate you must test that exact patch. Submit its patch_id only:
the program promotes byte-identical tested code through all existing correctness,
useful SIMD and stable-speed checks. Never regenerate a complete function.
The next feedback lists resources and eligible patch IDs. Tools consume the same
six model calls. Respect allowed_actions; reserve a later call to submit a candidate.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def tool_class():
    from eval.tsvc151.source_patch_tools import SourcePatchTools

    return SourcePatchTools


def hashes():
    names = (
        "source_patch_pilot.py",
        "source_patch_tools.py",
        "source_patch_native.py",
        "source_request.py",
        "cpp_probe_pilot.py",
        "early_campaign.py",
        "early_tools.py",
        "early_native.py",
    )
    return {
        **old.hashes(),
        **{
            "eval/tsvc151/" + name: digest(
                (ROOT / "eval/tsvc151" / name).read_text("utf-8")
            )
            for name in names
        },
    }


def parse_action(text):
    if not isinstance(text, str) or len(text) > 100000:
        raise ValueError("Expected a bounded JSON action")
    action = json.loads(text)
    if not isinstance(action, dict) or not isinstance(action.get("action"), str):
        raise ValueError("Expected one action object")
    if "original" in action:
        raise ValueError("original is fixed by SOURCE; only supply a replacement")
    fields = {
        "hypothesis": ("claim", "region_id", "replacement"),
        "candidate": ("patch_id",),
        "lookup": ("name",),
        "finish": ("reason",),
    }
    kind = action["action"]
    if kind not in fields:
        raise ValueError("Unknown action")
    for key in fields[kind]:
        if not isinstance(action.get(key), str) or not action[key].strip():
            raise ValueError(kind + " requires " + key)
    optional = {"explanation"} | ({"headers", "inputs"} if kind == "hypothesis" else set())
    if set(action) - {"action", *fields[kind], *optional}:
        raise ValueError("Unknown action fields; full candidate code is not accepted")
    return action


def remaining(protocol, *, turn, tokens, experiments, candidates, eligible, seconds):
    calls = protocol["calls"] - turn - 1
    actions = ["finish"]
    if calls > 0 and candidates < protocol["candidates"]:
        if eligible:
            actions.append("candidate")
        if experiments < protocol["experiments"] and calls >= 2:
            actions.append("hypothesis")
            if eligible or calls >= 3:
                actions.append("lookup")
    return {
        "model_calls": calls,
        "experiments": protocol["experiments"] - experiments,
        "candidate_requests": protocol["candidates"] - candidates,
        "tokens": protocol["tokens"] - tokens,
        "seconds": max(0, seconds),
        "context_tokens": protocol["context_tokens"],
        "allowed_actions": actions,
        "eligible_patch_ids": list(eligible),
    }


def historical_counts():
    previous = base_history()
    # The inherited comparison collector only initializes its fixed thirty cases.
    # This separate interaction pilot deliberately uses held-out corpus functions.
    counts = dict.fromkeys((row["id"] for row in catalog()["cases"]), 0)
    if set(previous["counts"]) - set(counts):
        raise ValueError("Historical source functions are outside the pinned corpus")
    counts.update(previous["counts"])
    receipts = list(previous["calls"])
    seen = {row["key"]: row["case"] for row in receipts}
    registry = ROOT / "work/source-patch-history.json"
    entries = read(registry)["runs"] if registry.exists() else []
    registered = {
        Path(entry["path"]).resolve(): entry["manifest_sha256"] for entry in entries
    }
    discovered = {
        path.parent.resolve()
        for path in (ROOT / "work").rglob("source-pilot.json")
        if read(path).get("version") == VERSION
    }
    for folder in sorted(set(registered) | discovered):
        if not folder.is_relative_to(ROOT.resolve()):
            raise ValueError("Source pilot outside workspace")
        if not (folder / "source-pilot.json").is_file():
            raise ValueError("Registered source pilot manifest missing")
        manifest = read(folder / "source-pilot.json")
        if (
            manifest.get("version") != VERSION
            or (folder in registered and identity(manifest) != registered[folder])
            or manifest.get("sha256")
            != identity({k: v for k, v in manifest.items() if k != "sha256"})
        ):
            raise ValueError("Historical source pilot changed")
        for task in manifest["tasks"]:
            arm = (folder / task["directory"]).resolve()
            if not arm.is_relative_to(folder) or not (arm / "protocol.json").is_file():
                raise ValueError("Historical source protocol missing")
            protocol = read(arm / "protocol.json")
            if (
                protocol.get("case") != task["case"]
                or protocol.get("version") != VERSION
                or identity(protocol) != task["protocol_sha256"]
            ):
                raise ValueError("Historical source protocol changed")
            ledger = arm / "calls.sqlite3"
            if not ledger.is_file():
                raise ValueError("Historical source call ledger missing")
            with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
                ids = [r[0] for r in db.execute("SELECT call_id FROM calls")]
            for call_id in ids:
                key, case = "call:" + call_id, task["case"]
                if key in seen:
                    if seen[key] != case:
                        raise ValueError("Historical call assigned to another function")
                    continue
                seen[key] = case
                counts[case] += 1
                receipts.append({"key": key, "case": case, "artifact": str(ledger)})
    return {"counts": counts, "calls": receipts, "total_direct_calls": sum(counts.values())}


def prepare(output, cases=CASES, *, budgets=None, context_tokens=24576):
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT):
        raise ValueError("Use a new output directory inside workspace")
    if type(context_tokens) is not int or context_tokens < 6144:
        raise ValueError("Explicit usable context_tokens required")
    cases = tuple(cases)
    if not cases or len(cases) != len(set(cases)):
        raise ValueError("Choose distinct known functions")
    corpus = {row["id"]: row for row in catalog()["cases"]}
    if any(case not in corpus for case in cases):
        raise ValueError("Unknown TSVC function")
    if budgets is None:
        budgets = http_json("http://127.0.0.1:8002/api/tsvc151")
    history = historical_counts()
    rows = {row["id"]: row for row in budgets["cases"]}
    plan = []
    for case in cases:
        if rows[case].get("budget_history_status") != "available":
            raise ValueError("Historical budget unavailable: " + case)
        available = rows[case]["remaining_requests"] - history["counts"][case]
        if available < LIMITS["calls"]:
            raise ValueError("Insufficient historical budget: " + case)
        source = (ROOT / corpus[case]["source"]).read_text("utf-8")
        if digest(source) != corpus[case]["source_sha256"]:
            raise ValueError("Pinned source changed")
        plan.append(
            {
                "case": case,
                "ui_remaining": rows[case]["remaining_requests"],
                "direct_calls_carried": history["counts"][case],
                "effective_remaining": available,
            }
        )
    output.mkdir(parents=True)
    write_json(output / "budgets-before.json", budgets)
    write_json(output / "historical-calls.json", history)
    tasks = []
    for case in cases:
        folder = output / case
        folder.mkdir()
        source = (ROOT / corpus[case]["source"]).read_text("utf-8")
        protocol = {
            "version": VERSION,
            "case": case,
            "source_sha256": digest(source),
            "helpers": hashes(),
            "implementation": implementation_hash(),
            "model": old.MODEL,
            "model_path": old.MODEL_PATH,
            "context_tokens": context_tokens,
            "system": SYSTEM,
            **LIMITS,
            "parameters": {
                "temperature": 0.6,
                "top_p": 0.95,
                "top_k": 20,
                "min_p": 0.0,
                "repeat_penalty": 1.0,
                "seed": 20261112,
                "max_tokens": 6144,
                "stream": False,
            },
            "scope": "Separate source-frame interaction development; not A/B/C evidence",
        }
        (folder / "source.cpp").write_bytes(source.encode())
        write_json(folder / "protocol.json", protocol)
        for kind in ("calls", "tools"):
            CallLedger(
                folder / (kind + ".sqlite3"),
                binding=identity(protocol),
                limit=protocol["calls"],
            )
        write_json(folder / "state.json", {"status": "prepared"})
        tasks.append(
            {"case": case, "directory": case, "protocol_sha256": identity(protocol)}
        )
    manifest = {
        "version": VERSION,
        "tasks": tasks,
        "budget_plan": plan,
        "context_tokens": context_tokens,
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "scope": "Held-out interaction pilot, no worked target transformations",
    }
    manifest["sha256"] = identity(manifest)
    write_json(output / "source-pilot.json", manifest)
    registry = ROOT / "work/source-patch-history.json"
    entries = read(registry)["runs"] if registry.exists() else []
    entries.append({"path": str(output), "manifest_sha256": identity(manifest)})
    write_json(registry, {"version": 1, "runs": entries})
    write_json(output / "state.json", {"status": "prepared"})
    return manifest


def dispatch(folder, action, protocol, source, turn, timeout):
    tools = tool_class()(
        folder / "source-tools", source, protocol["case"], timeout=min(timeout, 180)
    )
    kind = action["action"]
    if kind == "hypothesis":
        return tools.hypothesis(
            {k: v for k, v in action.items() if k not in {"action", "explanation"}}
        )
    if kind == "candidate":
        value = tools.promote(
            action["patch_id"], folder / f"turn-{turn:03d}", protocol, timeout=timeout
        )
        return {**value, "full_candidate_dispatched": True}
    if kind == "lookup":
        from eval.tsvc151.early_tools import EarlyTools

        return EarlyTools(folder / f"turn-{turn:03d}", timeout=min(timeout, 120)).lookup(
            action["name"]
        )
    return {"status": "model_finished", "reason": action["reason"]}


def _context(folder, source, protocol, state):
    path = folder / "context.json"
    if path.exists():
        return read(path)
    marker = folder / "initialization-reserved.json"
    if marker.exists():
        raise RuntimeError("Incomplete initialization; audit before retry")
    write_json(marker, {"source_sha256": digest(source), "reserved_at": time.time()})
    left = protocol["seconds"] - (time.time() - state["started_at"])
    if left < 30:
        raise RuntimeError("Insufficient initialization time")
    baseline = old.native(folder, baseline=True, timeout=min(1200, left))
    if not baseline.get("passed") or baseline.get("source_sha256") != digest(source):
        raise RuntimeError("Source/source baseline failed or binding changed")
    report = folder / "baseline/cases" / (protocol["case"] + ".json")
    brief = build_brief(
        source,
        baseline=read(folder / "source-measurement.json"),
        compiler_reports=read(report) if report.exists() else None,
    )
    write_json(folder / "brief.json", brief)
    left = protocol["seconds"] - (time.time() - state["started_at"])
    description = tool_class()(
        folder / "source-tools", source, protocol["case"], timeout=min(180, left)
    ).describe()
    context = {
        **brief["base"],
        "facts": brief["facts"],
        "target_function": protocol["case"],
        "source_regions": description,
        "limits": {k: protocol[k] for k in (*LIMITS, "context_tokens")},
        "remaining": remaining(
            protocol,
            turn=-1,
            tokens=0,
            experiments=0,
            candidates=0,
            eligible=[],
            seconds=left,
        ),
    }
    write_json(path, context)
    return context


def run_case(folder):
    folder = Path(folder).resolve()
    protocol = read(folder / "protocol.json")
    source = (folder / "source.cpp").read_text("utf-8")
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
        or protocol["source_sha256"] != digest(source)
    ):
        raise ValueError("Frozen source pilot implementation changed")
    with old.lock(folder):
        state = read(folder / "state.json")
        if state["status"] == "finished":
            old.terminal_receipt(folder, verify=True)
            return state
        existing = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        for name in ("calls", "tools"):
            if not (folder / (name + ".sqlite3")).is_file():
                raise RuntimeError("Required ledger missing; never reset a budget")
        model_ledger = CallLedger(
            folder / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        tool_ledger = CallLedger(
            folder / "tools.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        state.update(status="running", started_at=state.get("started_at", time.time()))
        write_json(folder / "state.json", state)
        deadline = state["started_at"] + protocol["seconds"]
        try:
            context = _context(folder, source, protocol, state)
            history, eligible = [], []
            tokens, experiments, candidates = 0, 0, 0
            for turn in range(protocol["calls"]):
                stage = f"turn-{turn:03d}"
                cached = any(r["stage"] == stage for r in model_ledger.rows())
                available = remaining(
                    protocol,
                    turn=turn - 1,
                    tokens=tokens,
                    experiments=experiments,
                    candidates=candidates,
                    eligible=eligible,
                    seconds=deadline - time.time(),
                )
                if not cached and (
                    (folder / "STOP").exists()
                    or (folder.parent / "STOP").exists()
                    or deadline - time.time() < 20
                    or available["allowed_actions"] == ["finish"]
                ):
                    state["stop_reason"] = (
                        "no_useful_actions"
                        if available["allowed_actions"] == ["finish"]
                        else "time_or_stop"
                    )
                    break
                state.update(turn=turn, phase="model", tokens=tokens)
                write_json(folder / "state.json", state)
                try:
                    reply = request(
                        build_messages(protocol["system"], context, history),
                        protocol,
                        model_ledger,
                        stage,
                        tokens,
                        deadline,
                    )
                except ValueError as error:
                    if not cached and str(error).startswith(
                        ("Context token budget", "Total token budget", "Wall time budget")
                    ):
                        state["stop_reason"] = str(error)
                        break
                    raise
                usage = reply.get("usage", {}).get("total_tokens")
                if type(usage) is not int or usage < 0:
                    raise RuntimeError("Unknown model usage; accounting cannot continue")
                tokens += usage
                choice = reply["choices"][0]
                action = {"action": "invalid"}
                charge = {"experiments": 0, "candidates": 0}
                try:
                    if choice.get("finish_reason") != "stop":
                        raise ValueError("Truncated output")
                    action = parse_action(choice["message"].get("content") or "")
                    kind = action["action"]
                    if kind not in available["allowed_actions"]:
                        raise ValueError("Action is not allowed with remaining resources")
                    if kind in {"lookup", "hypothesis"}:
                        charge["experiments"] = 1
                    elif kind == "candidate":
                        charge["candidates"] = 1
                        if action["patch_id"] not in eligible:
                            raise ValueError(
                                "candidate requires an eligible exact tested patch_id"
                            )
                except (ValueError, TypeError) as error:
                    result = {"status": "invalid_action", "error": str(error)}
                    dispatched = False
                else:
                    if kind == "finish":
                        result = {"status": "model_finished", "reason": action["reason"]}
                        dispatched = False
                    else:
                        payload = {"action": action, "model_reply_sha256": identity(reply)}
                        result = tool_ledger.success(stage, payload)
                        dispatched = True
                        if result is None:
                            ticket = tool_ledger.reserve(stage, payload)
                            left = deadline - time.time()
                            try:
                                if left < 20:
                                    result = {"status": "insufficient_time_for_action"}
                                else:
                                    state.update(phase=kind)
                                    write_json(folder / "state.json", state)
                                    result = dispatch(
                                        folder,
                                        action,
                                        protocol,
                                        source,
                                        turn,
                                        min(left, 1200 if kind == "candidate" else 180),
                                    )
                            except ValueError as error:
                                result = {
                                    "status": "invalid_tool_request",
                                    "error": str(error),
                                }
                            except Exception as error:
                                tool_ledger.finish(
                                    ticket, status="uncertain", error=str(error)
                                )
                                raise
                            tool_ledger.finish(ticket, status="success", response=result)
                experiments += charge["experiments"]
                candidates += charge["candidates"]
                if (
                    action["action"] == "hypothesis"
                    and result.get("executed") is True
                    and result.get("status") == "no_counterexample"
                    and isinstance(result.get("patch_id"), str)
                    and result["patch_id"] not in eligible
                ):
                    eligible.append(result["patch_id"])
                row = {
                    "turn": turn,
                    "action": action,
                    "result": result,
                    "model_reply_sha256": identity(reply),
                    "charged": charge,
                    "dispatched": dispatched,
                }
                if turn < len(existing):
                    saved = existing[turn]
                    if {k: v for k, v in saved.items() if k != "remaining"} != row:
                        raise ValueError("Saved turn differs from ledger evidence")
                    row = saved
                else:
                    row["remaining"] = remaining(
                        protocol,
                        turn=turn,
                        tokens=tokens,
                        experiments=experiments,
                        candidates=candidates,
                        eligible=eligible,
                        seconds=deadline - time.time(),
                    )
                history.append(row)
                write_json(folder / "results.json", history)
                if result.get("accepted") or action["action"] == "finish":
                    break
            state.update(
                status="finished",
                tokens=tokens,
                model_calls=len(model_ledger.rows()),
                experiments=experiments,
                candidate_requests=candidates,
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(
                status="needs_attention",
                error=str(error),
                seconds=time.time() - state["started_at"],
            )
            write_json(folder / "state.json", state)
            raise
        write_json(folder / "state.json", state)
        old.terminal_receipt(folder)
        return state


def aggregate(output):
    output = Path(output).resolve()
    rows = []
    for task in read(output / "source-pilot.json")["tasks"]:
        folder = (output / task["directory"]).resolve()
        if not folder.is_relative_to(output):
            raise ValueError("Pilot task outside workspace")
        state = read(folder / "state.json")
        if state["status"] == "finished":
            old.terminal_receipt(folder, verify=True)
        results = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        checks = [
            r["result"]
            for r in results
            if r["result"].get("full_candidate_dispatched") is True
        ]
        correct = [r for r in checks if r.get("public_passed") and r.get("closed_passed")]
        ledger = folder / "calls.sqlite3"
        if not ledger.exists() and state["status"] != "prepared":
            raise ValueError("Required model call ledger missing")
        calls = []
        if ledger.exists():
            with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
                calls = [
                    json.loads(row[0]) if row[0] else None
                    for row in db.execute("SELECT response FROM calls")
                ]
        usage = [row.get("usage", {}).get("total_tokens") if row else None for row in calls]
        known = [value for value in usage if type(value) is int and value >= 0]
        rows.append(
            {
                "case": task["case"],
                "state": state["status"],
                "model_calls": len(calls),
                "tokens": sum(known),
                "unknown_usage_calls": len(calls) - len(known),
                "seconds": state.get("seconds", 0),
                "executed_probes": sum(
                    r["action"]["action"] == "hypothesis"
                    and r["result"].get("executed") is True
                    and r["result"].get("status") in {"counterexample", "no_counterexample"}
                    for r in results
                ),
                "candidate_proposals": sum(
                    r["action"]["action"] == "candidate" for r in results
                ),
                "native_candidate_checks": len(checks),
                "correct": bool(correct),
                "useful_simd": any(r.get("substantive_simd") for r in correct),
                "stable_speed": any(
                    r.get("speed", {}).get("status") == "confirmed" for r in correct
                ),
                "accepted": any(r.get("accepted") for r in correct),
                "stop_reason": state.get("stop_reason"),
            }
        )
    return {
        "version": VERSION,
        "cases": rows,
        "total_model_calls": sum(r["model_calls"] for r in rows),
        "total_tokens": sum(r["tokens"] for r in rows),
        "unknown_usage_calls": sum(r["unknown_usage_calls"] for r in rows),
        "scope": "Interaction pilot, not the thirty-function A/B/C study",
        "larger_study_ready": False,
        "review": "Manual hypothesis review required before any comparative launch",
    }


def run(output):
    output = Path(output).resolve()
    manifest = read(output / "source-pilot.json")
    if (
        manifest["helpers"] != hashes()
        or manifest["implementation"] != implementation_hash()
        or manifest["sha256"]
        != identity({k: v for k, v in manifest.items() if k != "sha256"})
    ):
        raise ValueError("Frozen source pilot changed")
    with old.lock(output):
        for task in manifest["tasks"]:
            if (output / "STOP").exists():
                break
            folder = (output / task["directory"]).resolve()
            if (
                not folder.is_relative_to(output)
                or identity(read(folder / "protocol.json")) != task["protocol_sha256"]
            ):
                raise ValueError("Frozen task changed")
            write_json(output / "state.json", {"status": "running", **task})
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
            {"status": "stopped" if (output / "STOP").exists() else "finished"},
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", default=CASES)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output, args.cases)
    if args.run:
        run(args.output)
    if args.report:
        print(json.dumps(aggregate(args.output)), flush=True)
