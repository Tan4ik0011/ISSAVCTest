"""Bounded s124 continuation with measured values and unchanged final verification."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import sqlite3
import time
from contextlib import closing
from functools import partial
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import experiment_agent as old
from eval.tsvc151 import repair_pilot_v4 as previous
from eval.tsvc151.checked_plan import http_json, identity
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_dialogue_v4 import compact_result, parse_action
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_request import request

VERSION = "tsvc-runtime-value-repair-v1"
CASE = "s124"
PARENT = ROOT / "work/repair-interaction-20261112/run-v4-final" / CASE
REGISTRY = ROOT / "work/value-trace-history.json"
CAPS = dict(previous.LIMITS)
COUNTERS = ("compilation_requests", "experiments", "candidates", "lookups")
SYSTEM = """Continue the saved C++17 replacement under the exact SOURCE contract.
New measurements show actual inputs, conditions and computed SIMD variable values.
These are runtime observations on one input, not a proof for all inputs. Earlier
model analysis is UNVERIFIED and may be wrong. Follow the measured evidence and
the displayed current code. A failed candidate is not proof that SIMD is impossible.
Return one JSON action only:
{"action":"revise","patch_id":"current","reason":"specific observed error",
 "edits":[{"old":"unique text in current replacement","new":"minimal fix"}]}
All old fragments match the SAME current replacement simultaneously. They must be
unique and nonoverlapping. Keep earlier correct fixes; do not rewrite the whole body.
No ready transformation or manually corrected mathematical expression is supplied.
SOURCE, enclosing declarations and code outside the editable span stay fixed.
Preserve order, dependencies, bounds, inactive writes, signed zeros and nonfinite
behavior. No FMA, reassociation, fast-math, new restrict/alignment assumptions,
helpers, macros, pragmas, IO, assembly or threads. Approved optional headers only.
For an instruction reference: {"action":"lookup","name":"intrinsic"}.
After each new replacement passes the early checks, the controller automatically
submits the IDENTICAL saved bytes by patch_id to full correctness, SIMD and timing
checks. This consumes a full-check budget, no extra model call. Diagnostic copies
are never submitted. Do not resend the same unchanged code for another timing run.
If a full check rejects a replacement, use that result for the next focused edit.
{"action":"finish","reason":"specific remaining barrier or measured outcome"}
Do not infer an unestablished dependence from the mere presence of an index variable.
Every response, including an invalid one, spends a model call. Budgets include all
previous repair versions. Remaining resources are displayed; no hidden retries.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def hashes():
    return {
        **previous.hashes(),
        **{
            "eval/tsvc151/" + name: file_sha(ROOT / "eval/tsvc151" / name)
            for name in (
                "trace_repair_pilot.py",
                "value_trace_tools.py",
                "value_trace_native.py",
            )
        },
    }


def remaining_budget(prior):
    left = {key: CAPS[key] - prior.get(key, 0) for key in CAPS}
    if any(v < 0 for v in left.values()):
        raise ValueError("Historical resource cap exceeded; audit rather than reset")
    return left


def resources(limits, *, calls, tokens, counters, seconds):
    left = {key: limits[key] - counters[key] for key in COUNTERS}
    model_left = limits["calls"] - calls
    actions = ["finish"]
    if (
        model_left > 0
        and seconds >= 20
        and left["candidates"] > 0
        and left["compilation_requests"] > 0
        and left["experiments"] > 0
    ):
        actions.insert(0, "revise")
        if model_left > 1 and left["lookups"] > 0:
            actions.append("lookup")
    return {
        **left,
        "model_calls": model_left,
        "tokens": limits["tokens"] - tokens,
        "seconds": max(0, seconds),
        "context_tokens": 24576,
        "allowed_actions": actions,
    }


def trace_usable(result):
    return result.get("status") == "traced" and result.get("fidelity_passed") is True


def messages(context, current, history, remaining):
    packet = {
        **copy.deepcopy(context),
        "runtime_trace_applies_to_current": current["patch_id"]
        == context["initial_patch_id"],
        "current_saved_proposal": {"patch_id": "current", **current["request"]},
        "current_replacement_numbered": [
            {"line": i + 1, "code": s}
            for i, s in enumerate(current["request"]["replacement"].splitlines())
        ],
        "remaining": remaining,
    }
    packet.pop("initial_patch_id", None)
    packet["current_saved_proposal"].pop("region_id", None)
    packet["current_claim_is_unverified"] = True
    if history:
        row = history[-1]
        packet["previous_action"] = row["action"]
        packet["result"] = compact_result(row["result"])
        if row.get("full_result"):
            packet["full_check"] = compact_result(row["full_result"])
            packet["full_emission"] = row["full_result"].get("emission")
    return [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": json.dumps(
                packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ),
        },
    ]


def historical_usage():
    prior = previous.carried_usage(CASE)
    history = previous.historical_counts()
    direct = history["counts"][CASE]
    seen = {r["key"] for r in history["calls"]}
    if REGISTRY.exists():
        for item in read(REGISTRY)["runs"]:
            folder = Path(item["path"]).resolve()
            if not folder.is_relative_to(ROOT):
                raise ValueError("Historical trace outside workspace")
            protocol = read(folder / "protocol.json")
            if (
                protocol.get("version") != VERSION
                or identity(protocol) != item["protocol_sha256"]
            ):
                raise ValueError("Historical trace protocol changed")
            state = read(folder / "state.json")
            if state["status"] != "finished":
                raise ValueError("Stop and audit earlier trace continuation first")
            if state["status"] == "finished":
                old.terminal_receipt(folder, verify=True)
            with closing(
                sqlite3.connect((folder / "tools.sqlite3").as_uri() + "?mode=ro", uri=True)
            ) as db:
                uncertain = {
                    r[0]
                    for r in db.execute("SELECT call_id FROM calls WHERE status!='success'")
                }
            if uncertain:
                path = folder / "native-preflight-audit.json"
                audit = read(path) if path.exists() else {}
                if (
                    set(audit.get("resolved_call_ids", [])) != uncertain
                    or audit.get("native_dispatches") != 0
                ):
                    raise ValueError("Historical native dispatch is uncertain; audit first")
            with closing(
                sqlite3.connect((folder / "calls.sqlite3").as_uri() + "?mode=ro", uri=True)
            ) as db:
                calls = list(db.execute("SELECT call_id,status,response FROM calls"))
            ids = {"call:" + row[0] for row in calls}
            if ids & seen:
                raise ValueError("Copied trace ledger requires an attribution audit")
            seen.update(ids)
            if any(status != "success" or not response for _, status, response in calls):
                raise ValueError("Uncertain historical trace request")
            used_tokens = sum(json.loads(row[2])["usage"]["total_tokens"] for row in calls)
            prior["calls"] += len(calls)
            prior["tokens"] += used_tokens
            prior["seconds"] += state.get("seconds", 0)
            for key in COUNTERS:
                prior[key] += state.get("counters", {}).get(key, 0)
            direct += len(calls)
    return prior, direct


def prepare(output):
    coordination = ROOT / "work/value-trace-coordination"
    coordination.mkdir(parents=True, exist_ok=True)
    with old.lock(coordination):
        return _prepare(output)


def _prepare(output):
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT):
        raise ValueError("Use a fresh workspace directory")
    old.terminal_receipt(PARENT, verify=True)
    parent_protocol = read(PARENT / "protocol.json")
    if parent_protocol["implementation"] != implementation_hash():
        raise ValueError("Core verification changed")
    source = (PARENT / "source.cpp").read_text(encoding="utf-8")
    proposal = read(PARENT / "results.json")[-1]["proposal"]
    tools = RepairPatchTools(PARENT / "repair-tools", source, CASE)
    if tools.get_patch(proposal["patch_id"]) != proposal:
        raise ValueError("Latest saved parent patch changed")
    parent_result = tools.get_result(proposal["patch_id"])
    recipe = parent_result["counterexample"]["input_recipe"]
    prior, direct = historical_usage()
    limits = remaining_budget(prior)
    budgets = http_json("http://127.0.0.1:8002/api/tsvc151")
    row = next(r for r in budgets["cases"] if r["id"] == CASE)
    effective_remaining = row["remaining_requests"] - direct
    if (
        row.get("budget_history_status") != "available"
        or limits["calls"] < 1
        or effective_remaining < limits["calls"]
        or limits["seconds"] < 20
        or limits["tokens"] < 6144
        or limits["compilation_requests"] < 2
        or limits["experiments"] < 2
        or limits["candidates"] < 1
    ):
        raise ValueError("Insufficient carried budget for a diagnostic and a candidate")
    protocol = {
        "version": VERSION,
        "case": CASE,
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "source_sha256": previous.digest(source),
        "model": previous.old.MODEL,
        "model_path": previous.old.MODEL_PATH,
        "context_tokens": 24576,
        "parameters": parent_protocol["parameters"],
        **limits,
        "task_caps": CAPS,
        "carried_task_usage": prior,
        "historical_effective_remaining": effective_remaining,
        "runtime_receipt": parent_protocol["runtime_receipt"],
        "parent": str(PARENT),
        "parent_terminal_sha256": file_sha(PARENT / "terminal.json"),
        "parent_proposal": proposal,
        "task_contract": read(PARENT / "context.json")["contract"],
        "prior_model_analysis": read(PARENT / "context.json").get("carried_model_analysis"),
        "input_recipe": recipe,
        "trace_dispatches": 1,
        "automatic_full_validation": True,
        "accounting": "One measured diagnostic consumes one compilation request and one "
        "executed-experiment quota when run; actual compiler/binary counts "
        "are reported. Each newly passing patch is automatically fully checked "
        "by exact saved ID within the carried full-check quota. No model "
        "call is fabricated for automatic promotion. All old costs remain.",
    }
    output.mkdir(parents=True)
    (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
    for relative in (Path("description"), Path("patches") / proposal["patch_id"]):
        shutil.copytree(
            PARENT / "repair-tools" / relative, output / "repair-tools" / relative
        )
    if (
        RepairPatchTools(output / "repair-tools", source, CASE).get_patch(
            proposal["patch_id"]
        )
        != proposal
    ):
        raise ValueError("Imported patch differs")
    write_json(output / "protocol.json", protocol)
    write_json(output / "state.json", {"status": "prepared"})
    for name, limit in (("calls", limits["calls"]), ("tools", 2 * limits["calls"] + 2)):
        CallLedger(output / (name + ".sqlite3"), binding=identity(protocol), limit=limit)
    entries = read(REGISTRY)["runs"] if REGISTRY.exists() else []
    entries.append({"path": str(output), "protocol_sha256": identity(protocol)})
    write_json(REGISTRY, {"version": 1, "runs": entries})
    snapshot = output / "implementation"
    for name in protocol["helpers"]:
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    return protocol


def _once(ledger, stage, payload, operation):
    saved = ledger.success(stage, payload)
    if saved is not None:
        return saved
    ticket = ledger.reserve(stage, payload)
    began = time.monotonic()
    try:
        result = {**operation(), "action_seconds": time.monotonic() - began}
    except Exception as error:
        ledger.finish(
            ticket, status="uncertain", error=str(error), seconds=time.monotonic() - began
        )
        raise
    ledger.finish(
        ticket, status="success", response=result, seconds=time.monotonic() - began
    )
    return result


def _timeout(deadline, maximum):
    left = deadline - time.time()
    if left < 20:
        raise ValueError("Wall time budget exhausted before native dispatch")
    return min(maximum, left)


def _promote(tools, patch_id, output, protocol, deadline):
    return tools.promote(patch_id, output, protocol, timeout=_timeout(deadline, 1200))


def initialize(folder, source, protocol, tools_ledger, deadline):
    from eval.tsvc151.value_trace_tools import ValueTraceTools

    tools = RepairPatchTools(folder / "repair-tools", source, CASE)
    current = tools.get_patch(protocol["parent_proposal"]["patch_id"])
    patch_folder, _ = tools._patch(current["patch_id"])
    candidate = (patch_folder / "candidate.cpp").read_text(encoding="utf-8")
    diagnostic = _once(
        tools_ledger,
        "runtime-values",
        {"patch_id": current["patch_id"], "recipe": protocol["input_recipe"]},
        lambda: ValueTraceTools(
            folder / "diagnostic", source, candidate, CASE, timeout=_timeout(deadline, 240)
        ).trace(protocol["input_recipe"]),
    )
    desc = tools.describe()
    region = next(
        r for r in desc["regions"] if r["region_id"] == current["request"]["region_id"]
    )
    context = {
        "fixed_source": desc["function"],
        "environment_declarations": desc["environment_declarations"],
        "contract": protocol["task_contract"],
        "editable_region": {
            k: v
            for k, v in region.items()
            if k
            in {
                "code",
                "kind",
                "range",
                "preserved_before",
                "preserved_after",
                "visible_declarations",
                "already_declared_names",
                "replacement_rule",
            }
        },
        "initial_patch_id": current["patch_id"],
        "initial_failure": compact_result(tools.get_result(current["patch_id"])),
        "runtime_trace": diagnostic.get("feedback"),
        "prior_model_assumptions_unverified": protocol["prior_model_analysis"],
    }
    if (folder / "context.json").exists() and read(folder / "context.json") != context:
        raise ValueError("Saved trace context changed")
    write_json(folder / "context.json", context)
    return context, current, diagnostic


def run(output, *, diagnostic_only=False):
    folder = Path(output).resolve()
    protocol = read(folder / "protocol.json")
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
    ):
        raise ValueError("Frozen trace implementation changed")
    source = (folder / "source.cpp").read_text(encoding="utf-8")
    if previous.digest(source) != protocol["source_sha256"]:
        raise ValueError("Original SOURCE changed")
    with old.lock(folder):
        state = read(folder / "state.json")
        if state["status"] == "finished":
            old.terminal_receipt(folder, verify=True)
            return state
        state.update(status="running", started_at=state.get("started_at", time.time()))
        write_json(folder / "state.json", state)
        deadline = state["started_at"] + protocol["seconds"]
        model = CallLedger(
            folder / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        ledger = CallLedger(
            folder / "tools.sqlite3",
            binding=identity(protocol),
            limit=2 * protocol["calls"] + 2,
        )
        counters = dict.fromkeys(COUNTERS, 0)
        tokens, history, full_hashes = 0, [], set()
        try:
            context, current, diagnostic = initialize(
                folder, source, protocol, ledger, deadline
            )
            counters["compilation_requests"] = 1
            counters["experiments"] = diagnostic.get("experiments_executed", 0)
            if diagnostic_only and trace_usable(diagnostic):
                state.update(
                    status="diagnostic_ready",
                    counters=counters,
                    tokens=0,
                    model_calls=0,
                    seconds=time.time() - state["started_at"],
                )
                write_json(folder / "state.json", state)
                return state
            if not trace_usable(diagnostic):
                state["stop_reason"] = "runtime_trace_or_fidelity_failed"
            else:
                for turn in range(protocol["calls"]):
                    stage = f"turn-{turn:03d}"
                    cached = any(r["stage"] == stage for r in model.rows())
                    left = resources(
                        protocol,
                        calls=turn,
                        tokens=tokens,
                        counters=counters,
                        seconds=deadline - time.time(),
                    )
                    if not cached and (
                        (folder / "STOP").exists() or left["allowed_actions"] == ["finish"]
                    ):
                        state["stop_reason"] = "stop_or_no_useful_actions"
                        break
                    state.update(turn=turn, phase="model", tokens=tokens)
                    write_json(folder / "state.json", state)
                    message_path = folder / (stage + "-messages.json")
                    if message_path.exists():
                        prompt = read(message_path)
                    else:
                        prompt = messages(context, current, history, left)
                        write_json(message_path, prompt)
                    action_resources = json.loads(prompt[-1]["content"])["remaining"]
                    try:
                        reply = request(prompt, protocol, model, stage, tokens, deadline)
                    except ValueError as error:
                        if not cached and str(error).startswith(
                            (
                                "Context token budget",
                                "Total token budget",
                                "Wall time budget",
                            )
                        ):
                            state["stop_reason"] = str(error)
                            break
                        raise
                    usage = reply.get("usage", {}).get("total_tokens")
                    if type(usage) is not int or usage < 0:
                        raise RuntimeError("Unknown model token usage")
                    tokens += usage
                    choice = reply["choices"][0]
                    action = {"action": "invalid"}
                    full_result = None
                    try:
                        if choice.get("finish_reason") != "stop":
                            raise ValueError("Truncated model response")
                        action = parse_action(choice["message"].get("content") or "")
                        if action["action"] not in action_resources["allowed_actions"]:
                            raise ValueError(
                                "Use revise, lookup or finish from allowed_actions"
                            )
                        if action["action"] == "revise" and action["patch_id"] not in {
                            "current",
                            current["patch_id"],
                        }:
                            raise ValueError("Revise the current saved patch only")
                    except (ValueError, TypeError) as error:
                        result = {"status": "invalid_action", "error": str(error)}
                    else:
                        kind = action["action"]
                        if kind == "finish":
                            result = {
                                "status": "model_finished",
                                "reason": action["reason"],
                            }
                        else:
                            backend_action = {**action}
                            if kind == "revise":
                                backend_action["patch_id"] = current["patch_id"]

                            def perform(
                                _action=backend_action, _current=current, _turn=turn
                            ):
                                try:
                                    return previous.dispatch(
                                        folder,
                                        source,
                                        protocol,
                                        _action,
                                        _current,
                                        _turn,
                                        _timeout(deadline, 180),
                                    )
                                except ValueError as error:
                                    return {
                                        "status": "invalid_tool_request",
                                        "error": str(error),
                                    }

                            result = _once(
                                ledger,
                                stage,
                                {"action": backend_action, "reply_sha256": identity(reply)},
                                perform,
                            )
                            counters[
                                "compilation_requests" if kind == "revise" else "lookups"
                            ] += 1
                    if result.get("patch_id"):
                        tools = RepairPatchTools(folder / "repair-tools", source, CASE)
                        current = tools.get_patch(result["patch_id"])
                        if result.get("compiler_work_performed"):
                            counters["experiments"] += result.get("experiments_executed", 0)
                        if (
                            result.get("status") == "no_counterexample"
                            and result.get("executed")
                            and current["candidate_sha256"] not in full_hashes
                            and counters["candidates"] < protocol["candidates"]
                        ):
                            state.update(
                                phase="full_candidate", current_patch_id=current["patch_id"]
                            )
                            write_json(folder / "state.json", state)
                            full_result = _once(
                                ledger,
                                "full-after-" + stage,
                                {
                                    "patch_id": current["patch_id"],
                                    "automatic_after_early_pass": True,
                                },
                                partial(
                                    _promote,
                                    tools,
                                    current["patch_id"],
                                    folder / ("full-" + stage),
                                    protocol,
                                    deadline,
                                ),
                            )
                            counters["candidates"] += 1
                            full_hashes.add(current["candidate_sha256"])
                    history.append(
                        {
                            "turn": turn,
                            "action": action,
                            "result": result,
                            "full_result": full_result,
                            "proposal": current,
                            "reply_sha256": identity(reply),
                        }
                    )
                    write_json(folder / "results.json", history)
                    if result.get("status") == "model_finished":
                        state["stop_reason"] = "model_finished"
                        break
                    if (
                        full_result
                        and full_result.get("public_passed")
                        and full_result.get("closed_passed")
                        and full_result.get("substantive_simd")
                        and full_result.get("speed", {}).get("status") == "confirmed"
                    ):
                        state["stop_reason"] = "speed_confirmed_pending_review"
                        break
            state.update(
                status="finished",
                tokens=tokens,
                counters=counters,
                model_calls=len(model.rows()),
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(
                status="needs_attention",
                tokens=tokens,
                counters=counters,
                model_calls=len(model.rows()),
                error=str(error),
                seconds=time.time() - state["started_at"],
            )
            write_json(folder / "state.json", state)
            raise
        write_json(folder / "state.json", state)
        old.terminal_receipt(folder)
        return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--diagnostic-only", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        print(json.dumps(run(args.output, diagnostic_only=args.diagnostic_only)))
