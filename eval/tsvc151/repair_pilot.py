"""Bounded incremental-repair pilot, separate from frozen earlier studies."""

from __future__ import annotations

import argparse
import hashlib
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
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_dialogue import (
    EDIT_LIMITS,
    apply_revision,
    build_messages,
    parse_action,
)
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_patch_pilot import historical_counts as base_history
from eval.tsvc151.source_request import bounded_feedback, request

VERSION = "tsvc-minimal-repair-v1"
DEBUG = ("s124", "s128")
TRANSFER = ("s1221", "s272")
CASES = (*DEBUG, *TRANSFER)
LIMITS = {
    "calls": 10,
    "compilation_requests": 6,
    "experiments": 4,
    "candidates": 2,
    "lookups": 2,
    "seconds": 1800,
    "tokens": 120000,
}
SYSTEM = """Optimize the stated C++17 TSVC function under its exact contract.
SOURCE and preserved context are immutable. Never provide your own original code.
First return a short model analysis of the selected SOURCE region, without code:
{"action":"analyze","region_id":"supplied ID","reads":["..."],"writes":["..."],
 "index_updates":["..."],"dependencies":["... or unknown"]}
This is YOUR UNVERIFIED ASSUMPTION, not a source fact or a proof. Describe which
elements each scalar iteration reads/writes, changing indices and dependencies.
For a fresh task then propose one source replacement:
{"action":"hypothesis","region_id":"same ID","claim":"assumption to test",
 "replacement":"C++ replacing ONLY marked region","headers":["immintrin.h"]}
For debug tasks an old FAILED model patch is already supplied. Analyze SOURCE,
then repair that saved patch instead of proposing a new one. It is not a solution.
After ANY code error use a minimal literal revision of the CURRENT saved patch:
{"action":"revise","patch_id":"current ID","reason":"which observed error is fixed",
 "edits":[{"old":"unique exact excerpt from current replacement","new":"fixed excerpt"}]}
You may update headers or inputs explicitly on revise. Do not rewrite the whole
variant or alter unrelated expressions. At most8 nonoverlapping literal edits.
Do not replace the entire nontrivial body. Changes covering over40% are flagged
for review. If an excerpt occurs twice, include enough neighboring context.
Keep existing correct fixes. The feedback retains prior concrete compiler errors.
Read preserved_before, preserved_after and visible_declarations: declarations
there already EXIST and are not replaced. Do not redeclare them in the same scope.
BODY_INTERIOR keeps outer braces automatically: supply only interior statements.
FOR/IF regions replace the complete statement only; keep preserved return and
tsvc_observed_scalar code. No probe-only arrays, helpers or full-function headers.
Allowed headers:immintrin.h,cstdint,cstddef,cstring. No macros, pragmas, helpers,
allocation, IO, threads, assembly, FMA, fast-math, restrict or alignment promises.
Use instruction reference when uncertain about signatures or lanes:
{"action":"lookup","name":"intrinsic"}
A successful finite early experiment is not a proof. Once a patch passes, submit:
{"action":"candidate","patch_id":"eligible saved ID"}
The exact tested bytes undergo existing full correctness/SIMD/speed checks.
Never regenerate candidate code. After a correct but slow result you may revise
the same patch to improve performance, still using only model-chosen changes.
{"action":"finish","reason":"why no useful next action remains"}
Optional hypothesis/revise inputs add exact replay recipes to standard cases:
[{"n":40,"arrays":{"a":"80000000"}}]. Use SOURCE arrays a,b,c,d,e,x only,
hex float32 representations, and legal n/offset/seed/profile/index_pattern.
Do not guess test success. Use actual error, numbered code, access width and exact
input recipe. Respect displayed remaining resources. Every response consumes a
model call, including analysis, lookups, malformed actions and failed repairs.
Return ONE JSON action, no markdown or reasoning outside JSON.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def hashes():
    names = (
        "repair_pilot.py",
        "repair_dialogue.py",
        "repair_patch_tools.py",
        "repair_patch_native.py",
        "source_request.py",
        "source_patch_tools.py",
        "source_patch_native.py",
        "source_patch_pilot.py",
    )
    return {
        **old.hashes(),
        **{
            "eval/tsvc151/" + n: digest((ROOT / "eval/tsvc151" / n).read_text("utf-8"))
            for n in names
        },
    }


def historical_counts():
    base = base_history()
    counts = dict(base["counts"])
    receipts = list(base["calls"])
    seen = {r["key"]: r["case"] for r in receipts}
    registry = ROOT / "work/repair-pilot-history.json"
    registered = (
        {Path(r["path"]).resolve(): r["manifest_sha256"] for r in read(registry)["runs"]}
        if registry.exists()
        else {}
    )
    discovered = {
        p.parent.resolve()
        for p in (ROOT / "work").rglob("repair-pilot.json")
        if read(p).get("version") == VERSION
    }
    for folder in sorted(set(registered) | discovered):
        if (
            not folder.is_relative_to(ROOT.resolve())
            or not (folder / "repair-pilot.json").is_file()
        ):
            raise ValueError("Historical repair manifest missing or outside workspace")
        manifest = read(folder / "repair-pilot.json")
        if (
            manifest.get("version") != VERSION
            or manifest.get("sha256")
            != identity({k: v for k, v in manifest.items() if k != "sha256"})
            or (folder in registered and identity(manifest) != registered[folder])
        ):
            raise ValueError("Historical repair manifest changed")
        for task in manifest["tasks"]:
            arm = (folder / task["directory"]).resolve()
            if (
                not arm.is_relative_to(folder)
                or not (arm / "protocol.json").is_file()
                or not (arm / "calls.sqlite3").is_file()
            ):
                raise ValueError("Historical repair protocol or ledger missing")
            protocol = read(arm / "protocol.json")
            if (
                protocol.get("case") != task["case"]
                or protocol.get("version") != VERSION
                or identity(protocol) != task["protocol_sha256"]
            ):
                raise ValueError("Historical repair identity changed")
            with closing(
                sqlite3.connect((arm / "calls.sqlite3").as_uri() + "?mode=ro", uri=True)
            ) as db:
                ids = [r[0] for r in db.execute("SELECT call_id FROM calls")]
            for call_id in ids:
                key = "call:" + call_id
                case = task["case"]
                if key in seen:
                    if seen[key] != case:
                        raise ValueError("Historical attribution differs")
                    continue
                seen[key] = case
                counts[case] += 1
                receipts.append(
                    {"key": key, "case": case, "artifact": str(arm / "calls.sqlite3")}
                )
    return {"counts": counts, "calls": receipts, "total_direct_calls": sum(counts.values())}


def prepare(output, *, budgets=None):
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT):
        raise ValueError("Use a new workspace directory")
    budgets = budgets or http_json("http://127.0.0.1:8002/api/tsvc151")
    history = historical_counts()
    rows = {r["id"]: r for r in budgets["cases"]}
    corpus = {r["id"]: r for r in catalog()["cases"]}
    for case in TRANSFER:
        if case in old.COHORT:
            raise ValueError("Transfer function is in the fixed30")
    plan = []
    for case in CASES:
        if rows[case].get("budget_history_status") != "available":
            raise ValueError("Budget unavailable")
        left = rows[case]["remaining_requests"] - history["counts"][case]
        if left < LIMITS["calls"]:
            raise ValueError("Insufficient historical budget: " + case)
        plan.append(
            {
                "case": case,
                "effective_remaining": left,
                "ui_remaining": rows[case]["remaining_requests"],
                "direct_calls_carried": history["counts"][case],
            }
        )
    output.mkdir(parents=True)
    write_json(output / "budgets-before.json", budgets)
    write_json(output / "historical-calls.json", history)
    tasks = []
    for case in CASES:
        source = (ROOT / corpus[case]["source"]).read_text("utf-8")
        if digest(source) != corpus[case]["source_sha256"]:
            raise ValueError("Pinned source changed")
        seed = None
        if case in DEBUG:
            origin = ROOT / "work/source-frame-20261112/pilot-real2" / case / "results.json"
            last = read(origin)[-1]
            seed = {
                "origin": str(origin.relative_to(ROOT)),
                "origin_sha256": hashlib.sha256(origin.read_bytes()).hexdigest(),
                "origin_turn": last["turn"],
                "request": {
                    k: v
                    for k, v in last["action"].items()
                    if k in {"claim", "region_id", "replacement", "headers", "inputs"}
                },
            }
        protocol = {
            "version": VERSION,
            "case": case,
            "phase": "debug" if case in DEBUG else "transfer",
            "source_sha256": digest(source),
            "helpers": hashes(),
            "implementation": implementation_hash(),
            "context_tokens": 24576,
            "model": old.MODEL,
            "model_path": old.MODEL_PATH,
            "system": SYSTEM,
            **LIMITS,
            "edit_limits": EDIT_LIMITS,
            "seed": seed,
            "tool_dispatch_limit": LIMITS["calls"] + int(seed is not None),
            "accounting": (
                "Seed replay consumes native compilation/experiment quota and "
                "zero new model calls. Failed compiles do not consume executed "
                "experiments. Every model response consumes a call."
            ),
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
        }
        folder = output / case
        folder.mkdir()
        (folder / "source.cpp").write_bytes(source.encode())
        write_json(folder / "protocol.json", protocol)
        for kind, limit in (
            ("calls", protocol["calls"]),
            ("tools", protocol["tool_dispatch_limit"]),
        ):
            CallLedger(
                folder / (kind + ".sqlite3"), binding=identity(protocol), limit=limit
            )
        write_json(folder / "state.json", {"status": "prepared"})
        tasks.append(
            {
                "case": case,
                "directory": case,
                "phase": protocol["phase"],
                "protocol_sha256": identity(protocol),
            }
        )
    manifest = {
        "version": VERSION,
        "tasks": tasks,
        "budget_plan": plan,
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "limits": LIMITS,
        "context_tokens": 24576,
        "scope": (
            "Debug failed patches first; fresh transfer functions second. "
            "No30-case comparison or ready target solutions."
        ),
    }
    manifest["sha256"] = identity(manifest)
    write_json(output / "repair-pilot.json", manifest)
    registry = ROOT / "work/repair-pilot-history.json"
    entries = read(registry)["runs"] if registry.exists() else []
    entries.append({"path": str(output), "manifest_sha256": identity(manifest)})
    write_json(registry, {"version": 1, "runs": entries})
    write_json(output / "state.json", {"status": "prepared"})
    return manifest


def available(protocol, *, turn, tokens, counters, analyzed, current, eligible, seconds):
    left = protocol["calls"] - turn - 1
    actions = ["finish"]
    if left > 0:
        if not analyzed:
            actions.insert(0, "analyze")
        else:
            if eligible and counters["candidates"] < protocol["candidates"]:
                actions.append("candidate")
            if (
                left >= 2
                and counters["compilation_requests"] < protocol["compilation_requests"]
                and counters["experiments"] < protocol["experiments"]
            ):
                actions.append("revise" if current else "hypothesis")
            if (
                left >= 2
                and counters["lookups"] < protocol["lookups"]
                and (
                    "revise" in actions or "hypothesis" in actions or "candidate" in actions
                )
            ):
                actions.append("lookup")
    return {
        "model_calls": left,
        "tokens": protocol["tokens"] - tokens,
        "seconds": max(0, seconds),
        "context_tokens": 24576,
        "allowed_actions": actions,
        "eligible_patch_ids": eligible,
        "current_patch_id": current.get("patch_id") if current else None,
        **{k: protocol[k] - counters[k] for k in counters},
    }


def _tool(folder, source, protocol, timeout=180):
    return RepairPatchTools(
        folder / "repair-tools", source, protocol["case"], timeout=timeout
    )


def initialize(folder, source, protocol, state, ledger):
    context_path = folder / "context.json"
    if context_path.exists():
        if protocol["seed"]:
            if not (folder / "seed-result.json").is_file():
                raise RuntimeError("Seed evidence missing; native quota cannot be reset")
            seed = read(folder / "seed-result.json")
            saved = ledger.success(
                "seed", {"initial_failed_patch_replay": protocol["seed"]}
            )
            if saved != seed["result"]:
                raise ValueError("Seed replay differs from charged ledger evidence")
            if (
                read(context_path).get("debug_failed_seed", {}).get("proposal")
                != seed["proposal"]
            ):
                raise ValueError("Seed context changed")
        return read(context_path)
    marker = folder / "initialization-reserved.json"
    if marker.exists():
        raise RuntimeError("Incomplete initialization; audit rather than retry")
    write_json(marker, {"reserved_at": time.time()})
    start = time.monotonic()
    baseline = old.native(folder, baseline=True, timeout=1200)
    if not baseline.get("passed") or baseline.get("source_sha256") != digest(source):
        raise RuntimeError("Baseline failed")
    baseline_seconds = time.monotonic() - start
    brief = build_brief(
        source,
        baseline=read(folder / "source-measurement.json"),
        compiler_reports=read(folder / "baseline/cases" / (protocol["case"] + ".json")),
    )
    write_json(folder / "brief.json", brief)
    tools = _tool(folder, source, protocol)
    description = tools.describe()
    seed = None
    if protocol["seed"]:
        payload = {"initial_failed_patch_replay": protocol["seed"]}
        ticket = ledger.reserve("seed", payload)
        began = time.monotonic()
        try:
            result = {
                **tools.hypothesis(protocol["seed"]["request"]),
                "action_seconds": time.monotonic() - began,
            }
        except Exception as error:
            ledger.finish(ticket, status="uncertain", error=str(error))
            raise
        ledger.finish(ticket, status="success", response=result)
        seed = {"proposal": tools.get_patch(result["patch_id"]), "result": result}
    counters = {
        "compilation_requests": int(seed is not None),
        "experiments": seed["result"].get("experiments_executed", 0) if seed else 0,
        "candidates": 0,
        "lookups": 0,
    }
    context = {
        **brief["base"],
        "facts": brief["facts"],
        "source_regions": description,
        "debug_failed_seed": {**seed, "result": bounded_feedback(seed["result"])}
        if seed
        else None,
        "seed_is_untrusted_failed_model_code": bool(seed),
        "baseline_seconds": baseline_seconds,
        "limits": {k: protocol[k] for k in (*LIMITS, "context_tokens")},
        "edit_limits": EDIT_LIMITS,
        "remaining": available(
            protocol,
            turn=-1,
            tokens=0,
            counters=counters,
            analyzed=False,
            current=seed["proposal"] if seed else None,
            eligible=[],
            seconds=protocol["seconds"] - (time.time() - state["started_at"]),
        ),
    }
    if seed:
        write_json(folder / "seed-result.json", seed)
    write_json(context_path, context)
    return context


def dispatch(folder, source, protocol, action, current, turn, timeout):
    tools = _tool(folder, source, protocol, min(180, timeout))
    kind = action["action"]
    if kind == "analyze":
        if not any(
            r["region_id"] == action["region_id"] for r in tools.describe()["regions"]
        ):
            raise ValueError("Unknown SOURCE region")
        if current and action["region_id"] != current["request"]["region_id"]:
            raise ValueError("Analyze the current failed patch SOURCE region")
        return {"status": "analysis_recorded", "model_assumptions_unverified": action}
    if kind == "lookup":
        from eval.tsvc151.early_tools import EarlyTools

        return EarlyTools(folder / f"turn-{turn:03d}", timeout=min(120, timeout)).lookup(
            action["name"]
        )
    if kind == "candidate":
        return {
            **tools.promote(
                action["patch_id"], folder / f"turn-{turn:03d}", protocol, timeout=timeout
            ),
            "full_candidate_dispatched": True,
        }
    if kind == "revise":
        patch, revision = apply_revision(current, action)
        parent = tools.get_result(current["patch_id"])
        witness = parent.get("counterexample") or {}
        recipe = witness.get("input_recipe")
        if recipe is not None:
            inputs = list(patch.get("inputs", []))
            if recipe not in inputs:
                if len(inputs) >= 4:
                    raise ValueError(
                        "Reserve one explicit input slot for the parent counterexample"
                    )
                inputs.append(recipe)
            patch["inputs"] = inputs
            revision["mandatory_parent_input"] = recipe
        result = tools.hypothesis(patch)
        revision["parent_status"] = parent.get("status")
        if parent.get("status") == "compile_failed":
            revision["parent_compile_error_removed"] = result.get("compiled") is True
        if recipe is not None:
            revision["parent_input_check"] = tools.assess_input(result["patch_id"], recipe)
        return {**result, "revision": revision}
    patch = {k: v for k, v in action.items() if k not in {"action", "explanation"}}
    return tools.hypothesis(patch)


def run_case(folder):
    folder = Path(folder).resolve()
    protocol = read(folder / "protocol.json")
    source = (folder / "source.cpp").read_text("utf-8")
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
        or digest(source) != protocol["source_sha256"]
    ):
        raise ValueError("Frozen repair implementation changed")
    with old.lock(folder):
        state = read(folder / "state.json")
        if state["status"] == "finished":
            old.terminal_receipt(folder, verify=True)
            return state
        for kind in ("calls", "tools"):
            if not (folder / (kind + ".sqlite3")).is_file():
                raise RuntimeError("Required ledger missing")
        model = CallLedger(
            folder / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        tools = CallLedger(
            folder / "tools.sqlite3",
            binding=identity(protocol),
            limit=protocol["tool_dispatch_limit"],
        )
        state.update(status="running", started_at=state.get("started_at", time.time()))
        write_json(folder / "state.json", state)
        deadline = state["started_at"] + protocol["seconds"]
        existing = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        try:
            context = initialize(folder, source, protocol, state, tools)
            seed = (
                read(folder / "seed-result.json")
                if (folder / "seed-result.json").exists()
                else None
            )
            current = seed["proposal"] if seed else None
            counters = {
                "compilation_requests": int(seed is not None),
                "experiments": seed["result"].get("experiments_executed", 0) if seed else 0,
                "candidates": 0,
                "lookups": 0,
            }
            analyzed = False
            region = None
            eligible = []
            history = []
            tokens = 0
            for turn in range(protocol["calls"]):
                stage = f"turn-{turn:03d}"
                cached = any(r["stage"] == stage for r in model.rows())
                resources = available(
                    protocol,
                    turn=turn - 1,
                    tokens=tokens,
                    counters=counters,
                    analyzed=analyzed,
                    current=current,
                    eligible=eligible,
                    seconds=deadline - time.time(),
                )
                if not cached and (
                    (folder / "STOP").exists()
                    or (folder.parent / "STOP").exists()
                    or deadline - time.time() < 20
                    or resources["allowed_actions"] == ["finish"]
                ):
                    state["stop_reason"] = (
                        "no_useful_actions"
                        if resources["allowed_actions"] == ["finish"]
                        else "time_or_stop"
                    )
                    break
                state.update(turn=turn, phase="model", tokens=tokens)
                write_json(folder / "state.json", state)
                try:
                    reply = request(
                        build_messages(SYSTEM, context, history),
                        protocol,
                        model,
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
                    raise RuntimeError("Unknown usage; stop accounting")
                tokens += usage
                choice = reply["choices"][0]
                action = {"action": "invalid"}
                charge = dict.fromkeys(counters, 0)
                dispatched = False
                try:
                    if choice.get("finish_reason") != "stop":
                        raise ValueError("Truncated output")
                    action = parse_action(choice["message"].get("content") or "")
                    kind = action["action"]
                    if kind not in resources["allowed_actions"]:
                        raise ValueError(
                            "Use allowed_actions; after an error revise the current patch"
                        )
                    if kind == "hypothesis" and action["region_id"] != region:
                        raise ValueError("Use the analyzed SOURCE region")
                    if kind == "candidate" and action["patch_id"] not in eligible:
                        raise ValueError("Candidate must be an eligible exact patch")
                    if kind in {"hypothesis", "revise"}:
                        charge["compilation_requests"] = 1
                    if kind == "lookup":
                        charge["lookups"] = 1
                    if kind == "candidate":
                        charge["candidates"] = 1
                except (ValueError, TypeError) as error:
                    result = {"status": "invalid_action", "error": str(error)}
                else:
                    if kind == "finish":
                        result = {"status": "model_finished", "reason": action["reason"]}
                    else:
                        payload = {"action": action, "model_reply_sha256": identity(reply)}
                        result = tools.success(stage, payload)
                        dispatched = True
                        if result is None:
                            ticket = tools.reserve(stage, payload)
                            began = time.monotonic()
                            try:
                                state["phase"] = kind
                                write_json(folder / "state.json", state)
                                left = deadline - time.time()
                                result = (
                                    dispatch(
                                        folder,
                                        source,
                                        protocol,
                                        action,
                                        current,
                                        turn,
                                        min(1200 if kind == "candidate" else 180, left),
                                    )
                                    if left >= 20
                                    else {"status": "insufficient_time_for_action"}
                                )
                            except ValueError as error:
                                result = {
                                    "status": "invalid_tool_request",
                                    "error": str(error),
                                }
                            except Exception as error:
                                tools.finish(ticket, status="uncertain", error=str(error))
                                raise
                            result = {**result, "action_seconds": time.monotonic() - began}
                            tools.finish(ticket, status="success", response=result)
                if result.get("status") == "analysis_recorded":
                    analyzed = True
                    region = action["region_id"]
                if action["action"] in {"hypothesis", "revise"} and result.get("patch_id"):
                    current = _tool(folder, source, protocol).get_patch(result["patch_id"])
                    if result.get("compiler_work_performed"):
                        charge["experiments"] = result.get("experiments_executed", 0)
                    if (
                        result.get("status") == "no_counterexample"
                        and result.get("executed")
                        and result["patch_id"] not in eligible
                    ):
                        eligible.append(result["patch_id"])
                for key, value in charge.items():
                    counters[key] += value
                row = {
                    "turn": turn,
                    "action": action,
                    "result": result,
                    "proposal": current,
                    "charged": charge,
                    "dispatched": dispatched,
                    "model_reply_sha256": identity(reply),
                }
                if turn < len(existing):
                    saved = existing[turn]
                    if {k: v for k, v in saved.items() if k != "remaining"} != row:
                        raise ValueError("Saved repair turn differs from ledger")
                    row = saved
                else:
                    row["remaining"] = available(
                        protocol,
                        turn=turn,
                        tokens=tokens,
                        counters=counters,
                        analyzed=analyzed,
                        current=current,
                        eligible=eligible,
                        seconds=deadline - time.time(),
                    )
                history.append(row)
                write_json(folder / "results.json", history)
                if result.get("accepted") or action["action"] == "finish":
                    break
                if (
                    result.get("public_passed")
                    and result.get("closed_passed")
                    and result.get("speed", {}).get("status") == "confirmed"
                ):
                    state["stop_reason"] = "speed_confirmed_pending_manual_review"
                    break
            state.update(
                status="finished",
                model_calls=len(model.rows()),
                tokens=tokens,
                counters=counters,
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
    for task in read(output / "repair-pilot.json")["tasks"]:
        folder = (output / task["directory"]).resolve()
        if not folder.is_relative_to(output):
            raise ValueError("Task outside workspace")
        state = read(folder / "state.json")
        if state["status"] == "finished":
            old.terminal_receipt(folder, verify=True)
        history = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        native = [
            r["result"]
            for r in history
            if r["action"]["action"] in {"hypothesis", "revise"}
            and r["result"].get("compiler_work_performed")
        ]
        seed = (
            read(folder / "seed-result.json")
            if (folder / "seed-result.json").exists()
            else None
        )
        all_native = [seed["result"], *native] if seed else native
        checks = [
            r["result"] for r in history if r["result"].get("full_candidate_dispatched")
        ]
        correct = [r for r in checks if r.get("public_passed") and r.get("closed_passed")]
        with closing(
            sqlite3.connect((folder / "calls.sqlite3").as_uri() + "?mode=ro", uri=True)
        ) as db:
            calls = [
                dict(zip(("response", "seconds", "status"), r, strict=True))
                for r in db.execute("SELECT response,seconds,status FROM calls")
            ]
        usage = [
            json.loads(r["response"]).get("usage", {}).get("total_tokens")
            if r["response"]
            else None
            for r in calls
        ]
        known = [x for x in usage if type(x) is int and x >= 0]
        usage_rows = [
            json.loads(r["response"]).get("usage", {}) for r in calls if r["response"]
        ]
        tool_ledger = folder / "tools.sqlite3"
        with closing(sqlite3.connect(tool_ledger.as_uri() + "?mode=ro", uri=True)) as db:
            tool_states = [r[0] for r in db.execute("SELECT status FROM calls")]
        context = (
            read(folder / "context.json") if (folder / "context.json").exists() else {}
        )
        rows.append(
            {
                "case": task["case"],
                "phase": task["phase"],
                "state": state["status"],
                "model_calls": len(calls),
                "tokens": sum(known),
                "input_tokens": sum(r.get("prompt_tokens", 0) for r in usage_rows),
                "output_tokens": sum(r.get("completion_tokens", 0) for r in usage_rows),
                "token_breakdown_available": all(
                    type(r.get("prompt_tokens")) is int
                    and type(r.get("completion_tokens")) is int
                    for r in usage_rows
                ),
                "unknown_usage_calls": len(calls) - len(known),
                "unknown_tool_dispatches": sum(s != "success" for s in tool_states),
                "model_seconds": sum(r["seconds"] or 0 for r in calls),
                "seconds": state.get("seconds", 0),
                "baseline_seconds": context.get("baseline_seconds", 0),
                "early_action_seconds": sum(
                    r["result"].get("action_seconds", 0)
                    for r in history
                    if r["action"]["action"] in {"hypothesis", "revise"}
                ),
                "seed_action_seconds": seed["result"].get("action_seconds", 0)
                if seed
                else 0,
                "full_check_seconds": sum(r.get("action_seconds", 0) for r in checks),
                "seed_replays": int(seed is not None),
                "seed_compiled": bool(seed and seed["result"].get("compiled")),
                "seed_experiments_executed": seed["result"].get("experiments_executed", 0)
                if seed
                else 0,
                "replacement_compile_attempts": sum(
                    bool(r.get("compilation_attempted")) for r in native
                ),
                "compiled_replacements": len(
                    {r.get("candidate_sha256") for r in native if r.get("compiled")}
                ),
                "compiler_invocations": sum(
                    r.get("compiler_invocations", 0) for r in all_native
                ),
                "experiments_executed": sum(
                    r.get("experiments_executed", 0) for r in native
                ),
                "early_passed_replacements": len(
                    {
                        r.get("candidate_sha256")
                        for r in native
                        if r.get("status") == "no_counterexample"
                    }
                ),
                "full_candidate_checks": len(checks),
                "full_correct_replacements": len(
                    {r.get("binding", {}).get("candidate_sha256") for r in correct}
                ),
                "correct_function": bool(correct),
                "useful_simd_function": any(r.get("substantive_simd") for r in correct),
                "stable_speed_function": any(
                    r.get("speed", {}).get("status") == "confirmed" for r in correct
                ),
                "accepted_function": any(r.get("accepted") for r in correct),
                "pending_review": any(
                    r.get("status") == "pending_manual_review" for r in correct
                ),
                "stop_reason": state.get("stop_reason"),
            }
        )
    return {
        "version": VERSION,
        "cases": rows,
        "total_model_calls": sum(r["model_calls"] for r in rows),
        "total_tokens": sum(r["tokens"] for r in rows),
        "unknown_usage_calls": sum(r["unknown_usage_calls"] for r in rows),
        "main30_started": False,
        "optimization_success_is_separate_from_harness_functionality": True,
    }


def run(output, phase=None):
    output = Path(output).resolve()
    manifest = read(output / "repair-pilot.json")
    if (
        manifest["helpers"] != hashes()
        or manifest["implementation"] != implementation_hash()
        or manifest["sha256"]
        != identity({k: v for k, v in manifest.items() if k != "sha256"})
    ):
        raise ValueError("Frozen repair pilot changed")
    with old.lock(output):
        for task in manifest["tasks"]:
            if phase and task["phase"] != phase:
                continue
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
        complete = all(
            read(output / t["directory"] / "state.json")["status"] == "finished"
            for t in manifest["tasks"]
        )
        write_json(
            output / "state.json",
            {"status": "finished" if complete else "phase_complete", "phase": phase},
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=("debug", "transfer"))
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        run(args.output, args.phase)
    if args.report:
        print(json.dumps(aggregate(args.output)), flush=True)
