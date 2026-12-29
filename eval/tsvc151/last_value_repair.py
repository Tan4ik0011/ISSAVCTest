"""One remaining paid attempt with plain C++ input and unchanged native gates."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import trace_reference_repair as reference
from eval.tsvc151 import trace_repair_pilot as base
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_dialogue_v4 import parse_action
from eval.tsvc151.repair_patch_tools import RepairPatchTools

PARENT = ROOT / "work/value-trace-s124-20261112/run-reference-final"
SYSTEM = """Repair the saved CURRENT replacement, preserving the fixed SOURCE contract.
SOURCE and CURRENT are different code blocks. Only CURRENT is editable; declarations
outside its span stay in place. Copy old excerpts from CURRENT exactly. Each new
excerpt must actually differ. Prefer small literal edits, not a whole-loop rewrite.
Use the actual observations and compiler documentation. Earlier model explanations
are not facts. No ready transformation has been supplied. Preserve exact arithmetic,
bounds, dependencies, signed zeros, NaN/Inf behavior and all observed effects.
No FMA, fast-math, reassociation, new restrict/alignment assumptions or helpers.
Return only one JSON action:
{"action":"revise","patch_id":"current","reason":"specific observed discrepancy",
 "edits":[{"old":"unique exact CURRENT text","new":"actual changed text"}]}
or {"action":"finish","reason":"specific remaining barrier"}.
Any newly early-passing code is automatically fully checked by its saved ID.
All previous costs are carried; this is the final remaining model call.
"""


def build_prompt(source_function, current, region, contract, failure, trace, docs):
    lines = [
        "FIXED SOURCE (oracle):",
        "```cpp",
        source_function,
        "```",
        "CURRENT saved replacement (editable):",
        "```cpp",
        current["request"]["replacement"],
        "```",
        "Declarations already in scope (do not redeclare):",
        *[r["code"] for r in region.get("visible_declarations", [])],
        "Code retained BEFORE the replacement:",
        "```cpp",
        region["preserved_before"],
        "```",
        "Code retained AFTER the replacement:",
        "```cpp",
        region["preserved_after"],
        "```",
        "Size/alias/arithmetic contract:",
        json.dumps(contract, ensure_ascii=False),
        "CURRENT failure from the real C++ check:",
        json.dumps(failure.get("counterexample"), ensure_ascii=False),
        "HISTORICAL observations for an EARLIER vector candidate, not certification "
        "of CURRENT. Same fixed SOURCE and input recipe. Values below are measured "
        "C++ strings/bits, not a Python arithmetic model:",
        json.dumps(
            reference.compact_trace(trace), ensure_ascii=False, separators=(",", ":")
        ),
        "Instruction reference, verbatim from installed compiler headers:",
        json.dumps(docs, ensure_ascii=False, separators=(",", ":")),
        "Return one real minimal edit to CURRENT, or finish. No markdown in the response.",
    ]
    return "\n".join(lines)


def hashes():
    return {
        **reference.hashes(),
        "eval/tsvc151/last_value_repair.py": base.file_sha(__file__),
    }


def output_budget(prompt_tokens, remaining_tokens):
    result = min(2048, remaining_tokens - prompt_tokens)
    if result < 512:
        raise ValueError("Insufficient carried tokens for a minimal final response")
    return result


def prepare(output):
    reference.configure()
    output = Path(output).resolve()
    coordination = ROOT / "work/value-trace-coordination"
    coordination.mkdir(parents=True, exist_ok=True)
    with base.old.lock(coordination):
        if output.exists() or not output.is_relative_to(ROOT):
            raise ValueError("Use a fresh workspace directory")
        base.old.terminal_receipt(PARENT, verify=True)
        parent_protocol = base.read(PARENT / "protocol.json")
        source = (PARENT / "source.cpp").read_text(encoding="utf-8")
        if parent_protocol["implementation"] != implementation_hash():
            raise ValueError("Core verification changed")
        proposal = base.read(PARENT / "results.json")[-1]["proposal"]
        tools = RepairPatchTools(PARENT / "repair-tools", source, base.CASE)
        if tools.get_patch(proposal["patch_id"]) != proposal:
            raise ValueError("Current saved bytes changed")
        failure = tools.get_result(proposal["patch_id"])
        desc = tools.describe()
        region = next(
            r for r in desc["regions"] if r["region_id"] == proposal["request"]["region_id"]
        )
        prior, direct = base.historical_usage()
        limits = base.remaining_budget(prior)
        budgets = base.http_json("http://127.0.0.1:8002/api/tsvc151")
        row = next(r for r in budgets["cases"] if r["id"] == base.CASE)
        if (
            row.get("budget_history_status") != "available"
            or limits["calls"] != 1
            or limits["tokens"] < 2048
            or limits["seconds"] < 20
            or limits["compilation_requests"] < 1
            or limits["experiments"] < 1
            or limits["candidates"] < 1
            or row["remaining_requests"] - direct < 1
        ):
            raise ValueError("No carried budget for the final attempt")
        context = base.read(PARENT / "context.json")
        prompt = build_prompt(
            desc["function"],
            proposal,
            region,
            parent_protocol["task_contract"],
            failure,
            context["runtime_trace"],
            parent_protocol["compiler_reference"],
        )
        protocol = {
            "version": base.VERSION,
            "variant": "last-plain-cpp-input-v1",
            "case": base.CASE,
            "helpers": hashes(),
            "implementation": implementation_hash(),
            "source_sha256": base.previous.digest(source),
            "model": parent_protocol["model"],
            "model_path": parent_protocol["model_path"],
            "context_tokens": 24576,
            "parameters": parent_protocol["parameters"],
            **limits,
            "task_caps": reference.CAPS,
            "carried_task_usage": prior,
            "parent": str(PARENT),
            "parent_terminal_sha256": base.file_sha(PARENT / "terminal.json"),
            "parent_proposal": proposal,
            "automatic_full_validation": True,
            "runtime_receipt": parent_protocol["runtime_receipt"],
            "system": SYSTEM,
            "accounting": "One model call left. Cached observations are read-only context, "
            "with zero new native requests/experiments. All past costs remain. "
            "Only input presentation changes to plain fenced C++; exact native "
            "checks and saved patch promotion remain unchanged.",
        }
        model_messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ]
        rendered = base.old.http_json(
            base.old.API + "/apply-template",
            {
                "messages": model_messages,
                "add_generation_prompt": True,
                "chat_template_kwargs": protocol["parameters"]["chat_template_kwargs"],
            },
        )["prompt"]
        count = len(
            base.old.http_json(
                base.old.API + "/tokenize",
                {
                    "content": rendered,
                    "add_special": False,
                },
            )["tokens"]
        )
        protocol["parameters"] = dict(protocol["parameters"])
        protocol["parameters"]["max_tokens"] = output_budget(count, limits["tokens"])
        protocol["preflight_prompt_tokens"] = count
        output.mkdir(parents=True)
        (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
        (output / "prompt.txt").write_text(prompt, encoding="utf-8")
        protocol["prompt_sha256"] = base.file_sha(output / "prompt.txt")
        for relative in (Path("description"), Path("patches") / proposal["patch_id"]):
            shutil.copytree(
                PARENT / "repair-tools" / relative, output / "repair-tools" / relative
            )
        write_json(output / "protocol.json", protocol)
        write_json(output / "state.json", {"status": "prepared"})
        for name, limit in (("calls", 1), ("tools", 2)):
            CallLedger(
                output / (name + ".sqlite3"), binding=base.identity(protocol), limit=limit
            )
        entries = base.read(base.REGISTRY)["runs"]
        entries.append({"path": str(output), "protocol_sha256": base.identity(protocol)})
        write_json(base.REGISTRY, {"version": 1, "runs": entries})
        for name in protocol["helpers"]:
            target = output / "implementation" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        return protocol


def run(output):
    reference.configure()
    folder = Path(output).resolve()
    protocol = base.read(folder / "protocol.json")
    source = (folder / "source.cpp").read_text(encoding="utf-8")
    if (
        protocol["helpers"] != hashes()
        or protocol["implementation"] != implementation_hash()
        or protocol["source_sha256"] != base.previous.digest(source)
        or protocol["prompt_sha256"] != base.file_sha(folder / "prompt.txt")
    ):
        raise ValueError("Frozen final attempt changed")
    with base.old.lock(folder):
        state = base.read(folder / "state.json")
        if state["status"] == "finished":
            base.old.terminal_receipt(folder, verify=True)
            return state
        state.update(status="running", started_at=state.get("started_at", time.time()))
        write_json(folder / "state.json", state)
        deadline = state["started_at"] + protocol["seconds"]
        ledger = CallLedger(
            folder / "calls.sqlite3", binding=base.identity(protocol), limit=1
        )
        native = CallLedger(
            folder / "tools.sqlite3", binding=base.identity(protocol), limit=2
        )
        counters = dict.fromkeys(base.COUNTERS, 0)
        tokens = 0
        try:
            tools = RepairPatchTools(folder / "repair-tools", source, base.CASE)
            current = tools.get_patch(protocol["parent_proposal"]["patch_id"])
            reply = reference.request(
                [
                    {"role": "system", "content": SYSTEM},
                    {
                        "role": "user",
                        "content": (folder / "prompt.txt").read_text(encoding="utf-8"),
                    },
                ],
                protocol,
                ledger,
                "final-call",
                0,
                deadline,
            )
            tokens = reply.get("usage", {}).get("total_tokens")
            if type(tokens) is not int or tokens < 0:
                raise RuntimeError("Unknown model usage")
            action, full = {"action": "invalid"}, None
            try:
                choice = reply["choices"][0]
                if choice.get("finish_reason") != "stop":
                    raise ValueError("Truncated response")
                action = parse_action(choice["message"].get("content") or "")
                if action["action"] not in {"revise", "finish"}:
                    raise ValueError("Final call requires a real revision or finish")
                if action["action"] == "revise" and action["patch_id"] not in {
                    "current",
                    current["patch_id"],
                }:
                    raise ValueError("Only the saved current patch may be revised")
            except (ValueError, TypeError) as error:
                result = {"status": "invalid_action", "error": str(error)}
            else:
                if action["action"] == "finish":
                    result = {"status": "model_finished", "reason": action["reason"]}
                else:
                    backend = {**action, "patch_id": current["patch_id"]}

                    def execute():
                        try:
                            return base.previous.dispatch(
                                folder,
                                source,
                                protocol,
                                backend,
                                current,
                                0,
                                base._timeout(deadline, 180),
                            )
                        except ValueError as error:
                            return {"status": "invalid_tool_request", "error": str(error)}

                    result = base._once(
                        native,
                        "revision",
                        {"action": backend, "reply_sha256": base.identity(reply)},
                        execute,
                    )
                    counters["compilation_requests"] = 1
                    if result.get("patch_id"):
                        current = tools.get_patch(result["patch_id"])
                        counters["experiments"] = (
                            result.get("experiments_executed", 0)
                            if result.get("compiler_work_performed")
                            else 0
                        )
                    if result.get("status") == "no_counterexample" and result.get(
                        "executed"
                    ):
                        state["phase"] = "full_candidate"
                        write_json(folder / "state.json", state)
                        full = base._once(
                            native,
                            "full",
                            {"patch_id": current["patch_id"]},
                            lambda: tools.promote(
                                current["patch_id"],
                                folder / "full",
                                protocol,
                                timeout=base._timeout(deadline, 1200),
                            ),
                        )
                        counters["candidates"] = 1
            write_json(
                folder / "results.json",
                [
                    {
                        "turn": 0,
                        "action": action,
                        "result": result,
                        "full_result": full,
                        "proposal": current,
                    }
                ],
            )
            state.update(
                status="finished",
                model_calls=len(ledger.rows()),
                tokens=tokens,
                counters=counters,
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(
                status="needs_attention",
                model_calls=len(ledger.rows()),
                tokens=tokens,
                counters=counters,
                error=str(error),
                seconds=time.time() - state["started_at"],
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
