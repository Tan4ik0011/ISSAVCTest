"""Finite, source-bound repair by saved C++ node identifiers; no old-code copying."""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import time
from functools import partial
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import node_edits
from eval.tsvc151 import trace_reference_repair as reference
from eval.tsvc151 import trace_repair_pilot as base
from eval.tsvc151 import typed_value_repair as typed
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_task_brief import relevant_contract, relevant_declarations

PARENT = ROOT / "work/value-trace-s124-20261112/run-typed-final"
ORIGIN = ROOT / "work/value-trace-s124-20261112/run-reference-final"
CAPS = {
    **typed.CAPS,
    "calls": 23,
    "compilation_requests": 20,
    "experiments": 10,
    "seconds": 5400,
    "tokens": 201600,
}
ALLOWANCE = {
    "calls": 6,
    "compilation_requests": 6,
    "experiments": 6,
    "candidates": 2,
    "lookups": 0,
    "tokens": 48000,
    "seconds": 1800,
}
SYSTEM = """Repair the exact saved CURRENT C++17 replacement under fixed SOURCE semantics.
Choose existing editable expressions or simple statements by target_id. Return
only JSON; do not copy old text. Each target belongs to THIS saved replacement.
{"action":"revise","patch_id":"current","edits":[{"target_id":"supplied ID",
"code":"complete new expression or statement"}],"reason":"specific current error"}
or {"action":"finish","reason":"specific remaining barrier or measured outcome"}.
Make 1..4 focused nonoverlapping changes. Expression targets require expressions;
statement targets require one whole simple statement, not a block/control construct.
No per-fragment character cap is imposed. A truncated reply is never applied.
Declarations/code outside the editable replacement stay fixed and already exist.
Use the actual current diagnostic. A claim that an error was fixed is unverified
until the saved code compiles and passes the failing input. Keep previous fixes.
Preserve SOURCE FP evaluation order, signed zeros, NaNs/Infs, bounds, dependencies,
aliases and observable effects. No fast-math, FMA, reassociation, stronger alignment
or restrict assumptions, helpers, macros, pragmas, assembly, IO or threads.
No ready transformation has been supplied. Select the mathematical change yourself.
After structural validation the exact saved bytes go to existing early checks.
Newly passing bytes are automatically promoted by the SAME patch ID to full
correctness, useful additional SIMD and stable speed checks. Observations are not
proofs. Every response, including invalid ones, spends a model call. All historical
costs are retained. Resources and the current failure are shown after each action.
"""


def hashes():
    return {
        **typed.hashes(),
        **{
            "eval/tsvc151/" + name: base.file_sha(ROOT / "eval/tsvc151" / name)
            for name in (
                "node_edits.py",
                "node_patch_native.py",
                "node_patch_tools.py",
                "node_repair_pilot.py",
            )
        },
    }


def trial_limits(prior):
    remaining = {k: CAPS[k] - prior.get(k, 0) for k in CAPS}
    if any(v < 0 for v in remaining.values()):
        raise ValueError("Historical cap exceeded; never reset usage")
    return {k: min(remaining[k], ALLOWANCE[k]) for k in ALLOWANCE}


def current_failure(result):
    """Retain one actual error and its source mapping; never suggest replacement code."""
    status = result.get("status")
    if status in {"invalid_action", "invalid_tool_request", "node_rejected"}:
        return {
            "kind": "rejected_edit",
            "status": status,
            "candidate_unchanged": True,
            **{
                k: copy.deepcopy(result[k])
                for k in ("error", "reason", "diagnostics", "underlying_current_failure")
                if k in result
            },
        }
    if status == "compile_failed":
        report = next((r for r in result.get("reports", []) if r.get("error")), {})
        lines = str(
            report.get("error") or "\n".join(result.get("diagnostics", []))
        ).splitlines()
        errors = [i for i, line in enumerate(lines) if re.search(r"\berror:", line)]
        first = errors[0] if errors else 0
        end = errors[1] if len(errors) > 1 else len(lines)
        mappings = result.get("error_focus") or [{}]
        mapping = next((m for m in mappings if isinstance(m, dict)), {})
        return {
            "kind": "compilation",
            "status": status,
            "compiler": report.get("compiler"),
            "diagnostic": "\n".join(lines[first:end])[:2400],
            **{
                k: mapping[k]
                for k in (
                    "replacement_line",
                    "line_code",
                    "nearby_replacement_lines",
                    "mapping",
                )
                if k in mapping
            },
        }
    return {
        "kind": "executed_check" if result.get("executed") else "check_result",
        **{
            k: copy.deepcopy(result[k])
            for k in (
                "status",
                "error",
                "compiled",
                "executed",
                "counterexample",
                "revision",
                "failure_stage",
                "failure",
                "public_passed",
                "closed_passed",
                "substantive_simd",
                "speed",
                "emission",
                "timings",
            )
            if k in result
        },
    }


def with_parent_input(request, parent_result):
    request = copy.deepcopy(request)
    recipe = (parent_result.get("counterexample") or {}).get("input_recipe")
    if recipe is not None:
        inputs = request.setdefault("inputs", [])
        if recipe not in inputs:
            if len(inputs) >= 4:
                raise ValueError("No explicit input slot for the mandatory parent witness")
            inputs.append(copy.deepcopy(recipe))
    return request


def compile_progress(parent, result):
    old = current_failure(parent).get("diagnostic", "")
    first = next(
        (
            line.split("error:", 1)[1].strip()
            for line in old.splitlines()
            if "error:" in line
        ),
        None,
    )
    new_errors = [
        line.split("error:", 1)[1].strip()
        for report in result.get("reports", [])
        for line in str(report.get("error") or "").splitlines()
        if "error:" in line
    ]
    absent = (
        first not in new_errors
        if first and (new_errors or result.get("compiled"))
        else None
    )
    return {
        "candidate_compiles": result.get("compiled") is True,
        "previous_first_error": first,
        "previous_first_error_not_repeated": absent,
    }


def resources(protocol, turn, tokens, counters, deadline):
    return {
        **{k: max(0, protocol[k] - counters[k]) for k in base.COUNTERS},
        "model_calls": protocol["calls"] - turn,
        "tokens": protocol["tokens"] - tokens,
        "seconds": max(0, deadline - time.time()),
        "context_tokens": 24576,
        "ast_requests": protocol["ast_requests"] - counters["ast_requests"],
    }


def messages(context, current, catalog, failure, remaining):
    packet = {
        **context,
        "current_patch_id": "current",
        "current_replacement": current["request"]["replacement"],
        "current_failure": current_failure(failure),
        "editable_targets": [
            {
                k: t[k]
                for k in (
                    "target_id",
                    "kind",
                    "code",
                    "line",
                    "selection_basis",
                    "cursor_kind",
                )
                if k in t
            }
            for t in catalog["targets"]
        ],
        "catalog_binding": {
            k: catalog[k] for k in ("patch_id", "candidate_sha256", "replacement_sha256")
        },
        "remaining": remaining,
    }
    focus = packet["current_failure"]
    while focus.get("underlying_current_failure"):
        focus = focus["underlying_current_failure"]
    if focus.get("kind") == "compilation":
        packet.pop("instruction_reference", None)
    return [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": json.dumps(packet, ensure_ascii=False, separators=(",", ":")),
        },
    ]


def history_guard(folder, protocol):
    """All prior receipts remain fixed; one global lock excludes concurrent allocation."""
    expected = protocol["history_prefix"] + [
        {"path": str(folder), "protocol_sha256": base.identity(protocol)}
    ]
    if base.read(base.REGISTRY)["runs"] != expected:
        raise ValueError("Historical allocation changed; audit before further dispatch")
    for item in protocol["history_prefix"]:
        prior = Path(item["path"])
        if (
            base.file_sha(prior / "terminal.json")
            != protocol["history_terminals"][str(prior)]
        ):
            raise ValueError("Historical receipt changed")
        base.old.terminal_receipt(prior, verify=True)


def recorded_costs(ledger, native):
    calls, tools = ledger.rows(), native.rows()
    uncertain = []
    known_tokens = 0
    for row in calls:
        usage = ((row.get("response") or {}).get("usage") or {}).get("total_tokens")
        if row["status"] != "success" or type(usage) is not int or usage < 0:
            uncertain.append(row["stage"])
        else:
            known_tokens += usage
    ast = [r for r in tools if r["stage"].startswith(("catalog-", "validate-"))]
    early = [r for r in tools if r["stage"].startswith("early-")]
    counters = {
        "compilation_requests": len(early),
        "candidates": sum(r["stage"].startswith("full-") for r in tools),
        "experiments": sum(
            (r.get("response") or {}).get("experiments_executed", 0) for r in early
        ),
        "lookups": 0,
        "ast_requests": len(ast),
        "ast_parse_invocations": sum(
            (r.get("response") or {}).get("ast_parse_invocations", 0) for r in ast
        ),
    }
    return {
        "model_calls": len(calls),
        "tokens": known_tokens,
        "tokens_known": not uncertain,
        "unresolved_model_stages": uncertain,
        "unresolved_tool_stages": [r["stage"] for r in tools if r["status"] != "success"],
        "counters": counters,
    }


def prepare(output):
    output = Path(output).resolve()
    coordination = ROOT / "work/value-trace-coordination"
    coordination.mkdir(parents=True, exist_ok=True)
    with base.old.lock(coordination):
        if output.exists() or not output.is_relative_to(ROOT):
            raise ValueError("Use a fresh output directory inside this workspace")
        for folder in (PARENT, ORIGIN):
            base.old.terminal_receipt(folder, verify=True)
        parent, origin = (
            base.read(PARENT / "protocol.json"),
            base.read(ORIGIN / "protocol.json"),
        )
        source = (PARENT / "source.cpp").read_text(encoding="utf-8")
        if parent["implementation"] != implementation_hash() or source != (
            ORIGIN / "source.cpp"
        ).read_text(encoding="utf-8"):
            raise ValueError("Core verification or SOURCE changed")
        current = base.read(PARENT / "results.json")[-1]["proposal"]
        tools = RepairPatchTools(PARENT / "repair-tools", source, base.CASE)
        if tools.get_patch(current["patch_id"]) != current:
            raise ValueError("Exact current saved patch changed")
        prior, direct = base.historical_usage()
        limits = trial_limits(prior)
        budgets = base.http_json("http://127.0.0.1:8002/api/tsvc151")
        row = next(r for r in budgets["cases"] if r["id"] == base.CASE)
        if (
            row.get("budget_history_status") != "available"
            or row["remaining_requests"] - direct < limits["calls"]
            or min(
                limits[k]
                for k in ("calls", "compilation_requests", "experiments", "candidates")
            )
            < 1
        ):
            raise ValueError("Insufficient historical/global resources")
        desc = tools.describe()
        region = next(
            r for r in desc["regions"] if r["region_id"] == current["request"]["region_id"]
        )
        facts = relevant_declarations(source, current["request"]["replacement"])
        context = {
            "fixed_source": desc["function"],
            "fixed_global_declarations": facts["declarations"],
            "actual_types": facts["types"],
            "editable_source_range": region["range"],
            "already_visible_declarations": region["visible_declarations"],
            "preserved_before": region["preserved_before"],
            "preserved_after": region["preserved_after"],
            "task_contract": relevant_contract(origin["task_contract"], facts),
            "instruction_reference": origin["compiler_reference"],
        }
        prefix = base.read(base.REGISTRY)["runs"]
        parameters = reference.direct_parameters(parent["parameters"])
        parameters["response_format"] = node_edits.response_format()
        protocol = {
            "version": base.VERSION,
            "variant": "node-identified-local-repair-v1",
            "case": base.CASE,
            "helpers": hashes(),
            "implementation": implementation_hash(),
            "source_sha256": base.previous.digest(source),
            "model": parent["model"],
            "model_path": parent["model_path"],
            "context_tokens": 24576,
            "parameters": parameters,
            **limits,
            "ast_requests": 13,
            "tool_dispatch_limit": 20,
            "task_caps": CAPS,
            "additional_allowance": ALLOWANCE,
            "carried_task_usage": prior,
            "system": SYSTEM,
            "parent": str(PARENT),
            "parent_proposal": current,
            "parent_terminal_sha256": base.file_sha(PARENT / "terminal.json"),
            "runtime_receipt": parent["runtime_receipt"],
            "history_prefix": prefix,
            "history_terminals": {
                p["path"]: base.file_sha(Path(p["path"]) / "terminal.json") for p in prefix
            },
            "accounting": (
                "New explicit short trial: at most 6 model calls, 6 early compiler "
                "checks, 6 experiments, 2 full checks, 48000 tokens, 1800 seconds. All "
                "historical costs retained. Automatic AST metadata dispatches separately "
                "bounded at 13; compiler/runtime counts distinct. No hidden retries. "
                "Same SOURCE/numerical gates; no manually supplied mathematical correction."
            ),
        }
        output.mkdir(parents=True)
        (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
        write_json(output / "context.json", context)
        protocol["context_sha256"] = base.file_sha(output / "context.json")
        for relative in (Path("description"), Path("patches") / current["patch_id"]):
            shutil.copytree(
                PARENT / "repair-tools" / relative, output / "repair-tools" / relative
            )
        write_json(output / "protocol.json", protocol)
        write_json(output / "state.json", {"status": "prepared"})
        for name, limit in (
            ("calls", limits["calls"]),
            ("tools", protocol["tool_dispatch_limit"]),
        ):
            CallLedger(
                output / (name + ".sqlite3"), binding=base.identity(protocol), limit=limit
            )
        write_json(
            base.REGISTRY,
            {
                "version": 1,
                "runs": prefix
                + [{"path": str(output), "protocol_sha256": base.identity(protocol)}],
            },
        )
        for name in protocol["helpers"]:
            target = output / "implementation" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        return protocol


def run(output):
    from eval.tsvc151.node_patch_tools import NodePatchTools

    folder = Path(output).resolve()
    protocol = base.read(folder / "protocol.json")
    source = (folder / "source.cpp").read_text(encoding="utf-8")
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
        or protocol["source_sha256"] != base.previous.digest(source)
        or protocol["context_sha256"] != base.file_sha(folder / "context.json")
    ):
        raise ValueError("Frozen node repair protocol changed")
    with base.old.lock(ROOT / "work/value-trace-coordination"), base.old.lock(folder):
        state = base.read(folder / "state.json")
        if state["status"] == "finished":
            base.old.terminal_receipt(folder, verify=True)
            return state
        if any(
            not (folder / name).is_file() for name in ("calls.sqlite3", "tools.sqlite3")
        ):
            raise ValueError("Prepared ledger missing; audit before further dispatch")
        history_guard(folder, protocol)
        state.update(status="running", started_at=state.get("started_at", time.time()))
        write_json(folder / "state.json", state)
        deadline = state["started_at"] + protocol["seconds"]
        ledger = CallLedger(
            folder / "calls.sqlite3",
            binding=base.identity(protocol),
            limit=protocol["calls"],
        )
        native = CallLedger(
            folder / "tools.sqlite3",
            binding=base.identity(protocol),
            limit=protocol["tool_dispatch_limit"],
        )
        counters = {
            **dict.fromkeys(base.COUNTERS, 0),
            "ast_requests": 0,
            "ast_parse_invocations": 0,
        }
        tokens, history, fully_checked = 0, [], set()

        def metadata(stage, payload, action):
            if (
                native.success(stage, payload) is None
                and counters["ast_requests"] >= protocol["ast_requests"]
            ):
                raise ValueError("AST metadata quota exhausted")
            counters["ast_requests"] += 1
            result = base._once(native, stage, payload, action)
            counters["ast_parse_invocations"] += result.get("ast_parse_invocations", 0)
            return result

        def native_work(action):
            tools.timeout = base._timeout(deadline, 180)
            return action()

        def promote_checked(patch_id, destination):
            return tools.promote(
                patch_id, destination, protocol, timeout=base._timeout(deadline, 1200)
            )

        try:
            recorded = recorded_costs(ledger, native)
            if recorded["unresolved_model_stages"] or recorded["unresolved_tool_stages"]:
                raise ValueError("Call already reserved or failed; audit before retry")
            tools = NodePatchTools(folder / "repair-tools", source, base.CASE)
            current = tools.get_patch(protocol["parent_proposal"]["patch_id"])
            failure = tools.get_result(current["patch_id"])
            checked_failure = failure
            context = base.read(folder / "context.json")
            for turn in range(protocol["calls"]):
                messages_path = folder / f"turn-{turn:03d}" / "messages.json"
                left = resources(protocol, turn, tokens, counters, deadline)
                if not messages_path.exists() and (
                    left["seconds"] < 20
                    or left["tokens"] < 2048
                    or any(
                        left[k] < 1
                        for k in ("compilation_requests", "experiments", "candidates")
                    )
                ):
                    state["stop_reason"] = "no_remaining_useful_action"
                    break
                catalog = metadata(
                    f"catalog-{turn}",
                    {"patch_id": current["patch_id"]},
                    partial(native_work, partial(tools.describe_nodes, current)),
                )
                if not catalog.get("targets"):
                    state["stop_reason"] = "no_selectable_current_nodes"
                    break
                if messages_path.exists():
                    packet = base.read(messages_path)
                else:
                    packet = messages(context, current, catalog, failure, left)
                    messages_path.parent.mkdir(parents=True)
                    write_json(messages_path, packet)
                call_protocol = {
                    **protocol,
                    "parameters": {
                        **protocol["parameters"],
                        "response_format": node_edits.response_format(catalog),
                    },
                }
                try:
                    reply = reference.request(
                        packet, call_protocol, ledger, f"turn-{turn}", tokens, deadline
                    )
                except ValueError as error:
                    if str(error).startswith(
                        ("Context token budget", "Total token budget", "Wall time budget")
                    ):
                        state["stop_reason"] = str(error)
                        break
                    raise
                usage = reply.get("usage", {}).get("total_tokens")
                if type(usage) is not int or usage < 0:
                    raise RuntimeError(
                        "Unknown actual token usage; audit before continuing"
                    )
                tokens += usage
                action, result, full = {"action": "invalid"}, None, None
                try:
                    choice = reply["choices"][0]
                    action = node_edits.parse_action(
                        choice["message"].get("content") or "",
                        finish_reason=choice.get("finish_reason"),
                    )
                except (ValueError, TypeError) as error:
                    result = {"status": "invalid_action", "error": str(error)}
                else:
                    if action["action"] == "finish":
                        result = {"status": "model_finished", "reason": action["reason"]}
                    else:
                        try:
                            node_edits.apply_edit(current, catalog, action)
                        except (ValueError, TypeError) as error:
                            result = {"status": "invalid_tool_request", "error": str(error)}
                        else:
                            validation = metadata(
                                f"validate-{turn}",
                                {
                                    "patch_id": current["patch_id"],
                                    "catalog": base.identity(catalog),
                                    "action": action,
                                },
                                partial(
                                    native_work,
                                    partial(tools.validate_nodes, current, catalog, action),
                                ),
                            )
                            if not validation.get("structural_validated"):
                                result = validation
                            else:
                                proposed = with_parent_input(
                                    validation["updated_request"],
                                    checked_failure,
                                )
                                proposed["claim"] = (
                                    "Unverified model node-edit claim: "
                                    + action["reason"][:700]
                                )
                                counters["compilation_requests"] += 1
                                result = base._once(
                                    native,
                                    f"early-{turn}",
                                    {
                                        "request": proposed,
                                        "parent_patch_id": current["patch_id"],
                                    },
                                    partial(
                                        native_work, partial(tools.hypothesis, proposed)
                                    ),
                                )
                                counters["experiments"] += result.get(
                                    "experiments_executed", 0
                                )
                                if (
                                    result["candidate_sha256"]
                                    != validation["candidate_sha256"]
                                ):
                                    raise RuntimeError(
                                        "Validated and checked candidate bytes differ"
                                    )
                                revision = copy.deepcopy(validation["revision"])
                                if checked_failure.get("status") == "compile_failed":
                                    revision["compile_progress"] = compile_progress(
                                        checked_failure, result
                                    )
                                recipe = (checked_failure.get("counterexample") or {}).get(
                                    "input_recipe"
                                )
                                if recipe is not None:
                                    revision["parent_input_check"] = tools.assess_input(
                                        result["patch_id"], recipe
                                    )
                                result["revision"] = revision
                                current = tools.get_patch(result["patch_id"])
                                failure = result
                                checked_failure = result
                                if (
                                    result.get("status") == "no_counterexample"
                                    and result.get("executed")
                                    and current["candidate_sha256"] not in fully_checked
                                    and counters["candidates"] < protocol["candidates"]
                                ):
                                    counters["candidates"] += 1
                                    state["phase"] = "full_candidate"
                                    write_json(folder / "state.json", state)
                                    full = base._once(
                                        native,
                                        f"full-{turn}",
                                        {"patch_id": current["patch_id"]},
                                        partial(
                                            promote_checked,
                                            current["patch_id"],
                                            folder / f"full-{turn:03d}",
                                        ),
                                    )
                                    fully_checked.add(current["candidate_sha256"])
                                    failure = full
                                    checked_failure = full
                if result is None:
                    raise RuntimeError("Missing terminal action result")
                if result.get("status") in {
                    "invalid_action",
                    "invalid_tool_request",
                    "node_rejected",
                }:
                    failure = {
                        **result,
                        "underlying_current_failure": current_failure(checked_failure),
                    }
                history.append(
                    {
                        "turn": turn,
                        "action": action,
                        "result": result,
                        "full_result": full,
                        "proposal": current,
                    }
                )
                write_json(folder / "results.json", history)
                state.update(
                    turn=turn + 1,
                    model_calls=len(ledger.rows()),
                    tokens=tokens,
                    counters=counters,
                    seconds=time.time() - state["started_at"],
                )
                write_json(folder / "state.json", state)
                if action.get("action") == "finish":
                    state["stop_reason"] = "model_finished"
                    break
                if (
                    full
                    and full.get("public_passed")
                    and full.get("closed_passed")
                    and full.get("substantive_simd")
                    and full.get("speed", {}).get("status") == "confirmed"
                ):
                    state["stop_reason"] = "speed_confirmed_pending_review"
                    break
            state.setdefault("stop_reason", "model_call_limit")
            state.update(
                status="finished",
                seconds=time.time() - state["started_at"],
                **recorded_costs(ledger, native),
            )
        except Exception as error:
            state.update(
                status="needs_attention",
                error=str(error),
                seconds=time.time() - state["started_at"],
                **recorded_costs(ledger, native),
            )
            write_json(folder / "state.json", state)
            raise
        write_json(folder / "state.json", state)
        base.old.terminal_receipt(folder)
        return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        print(json.dumps(run(args.output)))
