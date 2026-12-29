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
from eval.tsvc151.repair_dialogue_v4 import (
    EDIT_LIMITS,
    apply_revision,
    build_messages,
    parse_action,
)
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.repair_pilot_v3 import historical_counts as base_history
from eval.tsvc151.source_request import bounded_feedback, request

VERSION = "tsvc-minimal-repair-v4"
DEBUG = ("s124", "s128")
TRANSFER = ("s1221", "s272")
CASES = (*DEBUG, *TRANSFER)
LIMITS = {
    "calls": 16,
    "compilation_requests": 12,
    "experiments": 6,
    "candidates": 2,
    "lookups": 2,
    "seconds": 3600,
    "tokens": 144000,
}
SYSTEM = """Optimize this C++17 TSVC function under its exact contract. SOURCE is fixed.
Before first code repair analyze SOURCE, unless carried_model_analysis already records
that earlier model analysis. Reuse that UNVERIFIED analysis without another model call.
Return only one JSON action:
{"action":"analyze","reads":["..."],"writes":["..."],
 "index_updates":["..."],"dependencies":["... or unknown"]}
No region ID is needed for analyze. These are UNVERIFIED MODEL ASSUMPTIONS.
Explain actual array element addresses read/written and how indices change in words.
Bare variable names are insufficient. Say unknown when a dependence is not established.
Regions R0,R1,... are exact AST spans; preserved_before/after and visible_declarations
show code that the program keeps. Never redeclare existing variables in the same scope.
A debug task supplies failed model code. After analysis, minimally revise that code:
{"action":"revise","patch_id":"current","reason":"observed error fixed",
 "edits":[{"old":"unique text in current replacement","new":"fixed text"}]}
Do not regenerate the whole replacement. Up to8 nonoverlapping literal edits; whole
nontrivial-body replacement is forbidden. Keep already correct fixes.
All old edit fragments match the ONE current_saved_proposal simultaneously, before any
edit is applied. Edits must not overlap. Do not quote older seed code or text produced
by another edit in the same action.
Read the actual diagnostic, code location, memory access width and replay input.
A prior input is retested automatically. If ACTION FORMAT was wrong, correct it first.
For a fresh task, after analysis choose a region and propose your own first change:
{"action":"hypothesis","region_id":"R1","claim":"assumption to test",
 "replacement":"C++ for ONLY that region","headers":["immintrin.h"]}
BODY_INTERIOR keeps outer braces: supply interior statements only. FOR/IF replaces the
complete statement; surrounding declarations, return and observed-scalar code stay in place.
No ready transformations are supplied. Preserve exact arithmetic, dependencies, bounds,
return value, observed scalar and pointer effects. No FMA, fast-math, new restrict,
alignment assumptions, helpers, macros, pragmas, allocation, IO, threads or assembly.
Allowed optional headers:immintrin.h,cstdint,cstddef,cstring, outside replacement text.
SIMD loads/stores affect every lane of their type; use reference rather than guessing:
{"action":"lookup","name":"intrinsic"}
A finite early pass is not a proof. Then submit the SAME checked replacement:
{"action":"candidate","patch_id":"current"}
The program sends identical saved bytes to full correctness/SIMD/speed checks.
Never send new full candidate code. current names exactly the displayed saved patch.
{"action":"finish","reason":"why no useful next action remains"}
Optional inputs on hypothesis/revise add legal n/offset/seed/profile/index_pattern and
hex float32 SOURCE arrays a,b,c,d,e,x. They never replace standard boundary cases.
Follow remaining.allowed_actions. Analysis, lookups, bad formats and failed fixes ALL
consume model calls. Budgets include the stopped development version; no free retries.
Do not copy backend hashes. No markdown or explanation outside the JSON action.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def hashes():
    names = (
        "repair_pilot.py",
        "repair_pilot_v2.py",
        "repair_pilot_v3.py",
        "repair_pilot_v4.py",
        "repair_dialogue_v4.py",
        "repair_dialogue_v3.py",
        "repair_dialogue_v2.py",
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
    registry = ROOT / "work/repair-pilot-v4-history.json"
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


def carried_usage(case):
    # Every development run of this task shares one cap, including prior v2 runs.
    # historical_counts() validates the manifests before prepare calls this helper.
    folders = {ROOT / "work/repair-interaction-20261112/run-v1" / case}
    for manifest in (ROOT / "work").rglob("repair-pilot.json"):
        data = read(manifest)
        if data.get("version") in {
            "tsvc-minimal-repair-v2",
            "tsvc-minimal-repair-v3",
            VERSION,
        }:
            folders.update(
                manifest.parent / task["directory"]
                for task in data["tasks"]
                if task["case"] == case
            )
    total = dict.fromkeys(LIMITS, 0)
    seen = set()
    for folder in sorted(folders):
        if not folder.exists():
            continue
        state = read(folder / "state.json")
        if state["status"] not in {"finished", "prepared"}:
            raise ValueError("Stop and audit earlier repair work before starting v4")
        with closing(
            sqlite3.connect((folder / "calls.sqlite3").as_uri() + "?mode=ro", uri=True)
        ) as db:
            calls = list(db.execute("SELECT call_id,status,response FROM calls"))
        with closing(
            sqlite3.connect((folder / "tools.sqlite3").as_uri() + "?mode=ro", uri=True)
        ) as db:
            tools = list(db.execute("SELECT call_id,status FROM calls"))
        if any(s != "success" or not r for _, s, r in calls) or any(
            s != "success" for _, s in tools
        ):
            raise ValueError("Earlier repair usage is uncertain; audit before continuing")
        keys = {"call:" + c[0] for c in calls} | {"tool:" + t[0] for t in tools}
        if keys & seen:
            if not keys <= seen:
                raise ValueError("Partially copied repair ledgers require an audit")
            continue
        seen.update(keys)
        usage = [json.loads(r)["usage"]["total_tokens"] for _, _, r in calls]
        if any(type(n) is not int or n < 0 for n in usage):
            raise ValueError("Unknown carried tokens")
        counters = state.get("counters", {})
        values = {
            "calls": len(calls),
            "tokens": sum(usage),
            "seconds": state.get("seconds", 0),
            **{
                k: counters.get(k, 0)
                for k in LIMITS
                if k not in {"calls", "tokens", "seconds"}
            },
        }
        if not keys and any(v for k, v in values.items() if k != "seconds"):
            raise ValueError("Charged repair work has no durable ledger")
        for key, value in values.items():
            if not isinstance(value, (int, float)) or value < 0:
                raise ValueError("Invalid carried resource count")
            total[key] += value
    return total


def resolve_action(action, current, description):
    action = dict(action)
    if action["action"] == "analyze":
        action["region_id"] = "SOURCE"
    if action["action"] == "hypothesis":
        regions = description["regions"]
        mapping = {f"R{i}": r["region_id"] for i, r in enumerate(regions)}
        mapping.update({r["region_id"]: r["region_id"] for r in regions})
        if action["region_id"] not in mapping:
            raise ValueError("Choose an editable SOURCE region R0,R1,..., not a patch hash")
        action["region_id"] = mapping[action["region_id"]]
    if action["action"] in {"revise", "candidate"}:
        if not current:
            raise ValueError("There is no current saved patch yet")
        if action["patch_id"] == "current":
            action["patch_id"] = current["patch_id"]
    return action


def debug_continuation(case, source):
    folder = ROOT / "work/repair-interaction-20261112/run-v3-final" / case
    if read(folder / "state.json")["status"] != "finished":
        raise ValueError("Finish v3 debug tasks before preparing v4")
    old.terminal_receipt(folder, verify=True)
    if (folder / "source.cpp").read_bytes() != source.encode() or read(
        folder / "protocol.json"
    )["source_sha256"] != digest(source):
        raise ValueError("Continuation SOURCE differs from immutable original")
    origin = folder / "results.json"
    history = read(origin)
    latest = next((r for r in reversed(history) if r.get("proposal")), None)
    if latest is None:
        raise ValueError("No saved v3 proposal to continue")
    proposal = _tool(folder, source, {"case": case}).get_patch(
        latest["proposal"]["patch_id"]
    )
    if proposal != latest["proposal"]:
        raise ValueError("Saved v3 proposal differs from sealed native bytes")
    provenance = {
        "origin": str(origin.relative_to(ROOT)),
        "origin_sha256": hashlib.sha256(origin.read_bytes()).hexdigest(),
        "source_sha256": digest(source),
    }
    seed = {
        **provenance,
        "origin_turn": latest["turn"],
        "request": proposal["request"],
        "request_sha256": identity(proposal["request"]),
        "patch_id": proposal["patch_id"],
        "candidate_sha256": proposal["candidate_sha256"],
    }
    analysis = next(
        (r for r in reversed(history) if r["result"].get("status") == "analysis_recorded"),
        None,
    )
    prior = (
        {
            **provenance,
            "origin_turn": analysis["turn"],
            "status": "UNVERIFIED MODEL ASSUMPTIONS",
            "action": analysis["action"],
        }
        if analysis
        else None
    )
    return seed, prior


def prepare(output, *, budgets=None):
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT):
        raise ValueError("Use a new workspace directory")
    for case in DEBUG:
        folder = ROOT / "work/repair-interaction-20261112/run-v3-final" / case
        if read(folder / "state.json")["status"] != "finished":
            raise ValueError("Finish v3 debug tasks before preparing v4")
    runtime_receipt = read(
        ROOT / "work/repair-interaction-20261112/runtime-v3-receipt.json"
    )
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
        seed, prior_analysis = None, None
        if case in DEBUG:
            seed, prior_analysis = debug_continuation(case, source)
        carried = carried_usage(case)
        effective = {k: LIMITS[k] - carried[k] for k in LIMITS}
        if (
            effective["calls"] < 1
            or effective["seconds"] < 20
            or effective["tokens"] < 6144
        ):
            raise ValueError("Cumulative repair-task budget exhausted: " + case)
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
            "runtime_receipt": runtime_receipt,
            "system": SYSTEM,
            **effective,
            "task_caps": LIMITS,
            "carried_task_usage": carried,
            "edit_limits": EDIT_LIMITS,
            "seed": seed,
            "prior_model_analysis": prior_analysis,
            "tool_dispatch_limit": effective["calls"] + int(seed is not None),
            "accounting": (
                "Seed replay consumes native compilation/experiment quota and "
                "zero new model calls. Failed compiles do not consume executed "
                "experiments. All earlier repair calls, tokens, native quotas and time are "
                "carried inside cumulative task_caps; no budget is reset. "
                "V4 explicitly extends cumulative caps from12 to16 model calls and "
                "from8 to12 compile requests; other cumulative caps remain unchanged. "
                "The last v3 saved proposal and its paid unverified source analysis "
                "are continued without restoring an older failed proposal."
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
                "response_format": {"type": "json_object"},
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
    registry = ROOT / "work/repair-pilot-v4-history.json"
    entries = read(registry)["runs"] if registry.exists() else []
    entries.append({"path": str(output), "manifest_sha256": identity(manifest)})
    write_json(registry, {"version": 1, "runs": entries})
    write_json(output / "state.json", {"status": "prepared"})
    return manifest


def available(protocol, *, turn, tokens, counters, analyzed, current, eligible, seconds):
    left = protocol["calls"] - turn - 1
    actions = ["finish"]
    if left > 0 and counters["candidates"] < protocol["candidates"]:
        if not analyzed:
            actions.insert(0, "analyze")
        else:
            if (
                current
                and current["patch_id"] in eligible
                and counters["candidates"] < protocol["candidates"]
            ):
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


class InitializationBudgetExhaustedError(ValueError):
    """No new native work is dispatched when the initialization budget runs out."""


def initialization_timeout(state, protocol, maximum):
    left = state["started_at"] + protocol["seconds"] - time.time()
    if left < 20:
        raise InitializationBudgetExhaustedError(
            "Wall time budget exhausted during initialization"
        )
    return min(maximum, left)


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
    baseline = old.native(
        folder, baseline=True, timeout=initialization_timeout(state, protocol, 1200)
    )
    if not baseline.get("passed") or baseline.get("source_sha256") != digest(source):
        raise RuntimeError("Baseline failed")
    baseline_seconds = time.monotonic() - start
    brief = build_brief(
        source,
        baseline=read(folder / "source-measurement.json"),
        compiler_reports=read(folder / "baseline/cases" / (protocol["case"] + ".json")),
    )
    write_json(folder / "brief.json", brief)
    tools = _tool(
        folder, source, protocol, timeout=initialization_timeout(state, protocol, 180)
    )
    description = tools.describe()
    seed = None
    if protocol["seed"]:
        # Describe may consume the remaining time; seed gets its own fresh bound.
        tools = _tool(
            folder, source, protocol, timeout=initialization_timeout(state, protocol, 180)
        )
        payload = {"initial_failed_patch_replay": protocol["seed"]}
        ticket = ledger.reserve("seed", payload)
        began = time.monotonic()
        try:
            result = {
                **tools.hypothesis(protocol["seed"]["request"]),
                "action_seconds": time.monotonic() - began,
            }
            for key in ("patch_id", "candidate_sha256"):
                if result.get(key) != protocol["seed"][key]:
                    raise ValueError("Replayed v3 seed changed exact " + key)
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
        "carried_model_analysis": protocol.get("prior_model_analysis"),
        "baseline_seconds": baseline_seconds,
        "limits": {k: protocol[k] for k in (*LIMITS, "context_tokens")},
        "edit_limits": EDIT_LIMITS,
        "remaining": available(
            protocol,
            turn=-1,
            tokens=0,
            counters=counters,
            analyzed=bool(protocol.get("prior_model_analysis")),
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
            try:
                context = initialize(folder, source, protocol, state, tools)
            except InitializationBudgetExhaustedError as error:
                state.update(
                    status="finished",
                    stop_reason=str(error),
                    model_calls=len(model.rows()),
                    tokens=0,
                    counters=dict.fromkeys(
                        ("compilation_requests", "experiments", "candidates", "lookups"), 0
                    ),
                    seconds=time.time() - state["started_at"],
                )
                write_json(folder / "state.json", state)
                old.terminal_receipt(folder)
                return state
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
            analyzed = bool(protocol.get("prior_model_analysis"))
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
                        build_messages(protocol["system"], context, history),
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
                model_action = action
                charge = dict.fromkeys(counters, 0)
                dispatched = False
                try:
                    if choice.get("finish_reason") != "stop":
                        raise ValueError("Truncated output")
                    model_action = parse_action(choice["message"].get("content") or "")
                    action = resolve_action(
                        model_action, current, context["source_regions"]
                    )
                    kind = action["action"]
                    if kind not in resources["allowed_actions"]:
                        raise ValueError(
                            "Use allowed_actions; after an error revise the current patch"
                        )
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
                    "model_action": model_action,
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
