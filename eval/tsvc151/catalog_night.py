"""Sequential, resumable full-catalog night; native work stays in isolated tools.

First cover the catalog with one call per eligible case, then spend at most two
additional calls on bound node repairs. Interrupted dispatches require an audit.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151 import experiment_agent as old
from eval.tsvc151 import node_edits
from eval.tsvc151 import source_patch_pilot as pilot
from eval.tsvc151.checked_plan import identity
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.node_patch_tools import NodePatchTools, helper_hashes
from eval.tsvc151.source_request import bounded_feedback
from eval.tsvc151.trace_reference_repair import request

VERSION = "tsvc-catalog-night-v1"
SECONDS = 12 * 3600
SYSTEM = (
    pilot.SYSTEM
    + """
This is the initial coverage pass. Return one hypothesis action, or finish.
There is exactly ONE model call for this initial pass. The controller automatically
promotes your exact saved patch_id if the early checks pass; do not ask for another
call to submit it. All strict correctness, SIMD and stable speed gates still apply.
All source and dependence contracts apply; a finite early check is not a proof.
No universal trace tool is available: function-specific traces are not applicable.
"""
)
REPAIR_SYSTEM = """Repair the current saved C++17 proposal using supplied exact node IDs.
Return ONE JSON object:
{"action":"revise","patch_id":"current","edits":[{"target_id":"supplied ID",
"code":"complete replacement expression or statement"}],"reason":"specific reason"}
or {"action":"finish","reason":"reason"}. Use at most four non-overlapping nodes.
The isolated AST validator checks syntax/category before the same source-bound
early checks and byte-identical full promotion. Preserve exact FP, operation order,
aliasing, dependence, bounds, observations and C++17. No FMA, fast-math, restrict,
new alignment assumptions, allocation, IO, threads, assembly, macros or pragmas.
Use the actual feedback; an early pass is not proof or a speed result.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def hashes():
    return {
        **pilot.hashes(),
        **helper_hashes(),
        "catalog_night.py": digest(Path(__file__).read_text("utf-8")),
        "model_call_ledger.py": digest(
            Path(__file__).with_name("model_call_ledger.py").read_text("utf-8")
        ),
        "trace_reference_repair.py": digest(
            Path(__file__).with_name("trace_reference_repair.py").read_text("utf-8")
        ),
    }


def prepare(output, budget_snapshot, runtime_snapshot=None):
    """Freeze source, helpers and the externally reconciled historical budgets."""
    output = Path(output).resolve()
    if not budget_snapshot.get("audit", {}).get("complete"):
        raise ValueError(
            "Historical budget audit is incomplete; inspect issues before launch"
        )
    if output.exists() or not output.is_relative_to(ROOT.resolve()):
        raise ValueError("Use a new output directory inside the workspace")
    corpus = catalog()["cases"]
    budgets = budget_snapshot["cases"]
    tasks, protocols = [], []
    frozen_helpers, implementation = hashes(), implementation_hash()
    for case in corpus:
        case_id = case["id"]
        row = budgets[case_id]
        available = row["remaining_requests"]
        if type(available) is not int or available < 0:
            raise ValueError("Explicit reconciled nonnegative request budget required")
        calls = 0 if row.get("quarantined") else min(3, available)
        source = (ROOT / case["source"]).read_text("utf-8")
        if digest(source) != case["source_sha256"]:
            raise ValueError("Pinned source changed: " + case_id)
        protocol = {
            "version": VERSION,
            "case": case_id,
            "source_sha256": digest(source),
            "helpers": frozen_helpers,
            "implementation": implementation,
            "model": old.MODEL,
            "model_path": old.MODEL_PATH,
            "context_tokens": 24576,
            "calls": calls,
            "tokens": 24000,
            "seconds": 600,
            "parameters": {
                "temperature": 0.6,
                "top_p": 0.95,
                "top_k": 20,
                "min_p": 0.0,
                "repeat_penalty": 1.0,
                "seed": 20261113,
                "max_tokens": 3072,
                "stream": False,
                "chat_template_kwargs": {"enable_thinking": False},
            },
            "system": SYSTEM,
            "repair_system": REPAIR_SYSTEM,
            "trace": "not_applicable: no universal function-specific trace tool",
            "runtime_snapshot": runtime_snapshot,
        }
        tasks.append(
            {
                "case": case_id,
                "directory": case_id,
                "calls": calls,
                "protocol_sha256": identity(protocol),
            }
        )
        protocols.append((case_id, source, protocol))
    manifest = {
        "version": VERSION,
        "tasks": tasks,
        "seconds": SECONDS,
        "helpers": frozen_helpers,
        "implementation": implementation,
        "budget_sha256": identity(budget_snapshot),
        "model_endpoint": old.API,
        "total_call_cap": sum(t["calls"] for t in tasks),
        "total_token_cap": sum(bool(t["calls"]) for t in tasks) * 24000,
        "runtime_identity": "model_alias/model_path/n_ctx checked before every new call",
    }
    manifest["sha256"] = identity(manifest)
    output.mkdir(parents=True)
    write_json(output / "budgets-before.json", budget_snapshot)
    for case_id, source, protocol in protocols:
        folder = output / case_id
        folder.mkdir()
        (folder / "source.cpp").write_bytes(source.encode())
        write_json(folder / "protocol.json", protocol)
        if protocol["calls"]:
            for name, limit in (("calls", protocol["calls"]), ("tools", 32)):
                CallLedger(
                    folder / (name + ".sqlite3"), binding=identity(protocol), limit=limit
                )
        write_json(
            folder / "state.json",
            {"status": "prepared" if protocol["calls"] else "budget_unavailable"},
        )
    write_json(output / "catalog-night.json", manifest)
    write_json(output / "state.json", {"status": "prepared"})
    allocation = ROOT / "work/.catalog-night-allocation"
    allocation.mkdir(parents=True, exist_ok=True)
    with old.lock(allocation):
        registry = ROOT / "work/catalog-night-history.json"
        registered = read(registry) if registry.exists() else {"version": 1, "runs": []}
        registered["runs"].append(
            {"path": str(output), "manifest_sha256": identity(manifest)}
        )
        write_json(registry, registered)
    return manifest


def operation(ledger, stage, payload, invoke):
    """Reserve every native operation once; never retry uncertain external work."""
    result = ledger.success(stage, payload)
    if result is not None:
        return result
    ticket = ledger.reserve(stage, payload)
    try:
        result = invoke()
    except Exception as error:
        ledger.finish(ticket, status="uncertain", error=str(error))
        raise
    ledger.finish(ticket, status="success", response=result)
    return result


def health(protocol, deadline=None):
    def timeout():
        left = 20 if deadline is None else min(20, deadline - time.time())
        if left <= 0:
            raise RuntimeError("Night wall time exhausted during health check")
        return left

    props = old.http_json(old.API + "/props", timeout=timeout())
    if (
        props.get("model_alias") != protocol["model"]
        or props.get("model_path") != protocol["model_path"]
        or props.get("default_generation_settings", {}).get("n_ctx") != 24576
    ):
        raise RuntimeError("Frozen model runtime identity changed")
    if (
        protocol.get("runtime_snapshot") is not None
        and {k: v for k, v in props.items() if k != "media_marker"}
        != {k: v for k, v in protocol["runtime_snapshot"].items() if k != "media_marker"}
    ):
        raise RuntimeError("Frozen model runtime properties changed")
    if any(
        slot.get("is_processing")
        for slot in old.http_json(old.API + "/slots", timeout=timeout())
    ):
        raise RuntimeError("Model occupied; refusing overlapping work")
    subprocess.run(
        ["docker", "info", "--format", "{{.ServerVersion}}"],
        capture_output=True,
        check=True,
        timeout=timeout(),
    )


def _ledgers(folder, protocol):
    if any(not (folder / (name + ".sqlite3")).is_file() for name in ("calls", "tools")):
        raise RuntimeError("Required ledger missing; never reset request budget")
    return (
        CallLedger(
            folder / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        ),
        CallLedger(folder / "tools.sqlite3", binding=identity(protocol), limit=32),
    )


def _usage(ledger):
    total = 0
    for row in ledger.rows():
        value = (row["response"] or {}).get("usage", {}).get("total_tokens")
        if row["status"] != "success" or type(value) is not int or value < 0:
            raise RuntimeError("Uncertain model call or token usage; audit required")
        total += value
    return total


def run_stage(folder, protocol, turn, deadline):
    source = (folder / "source.cpp").read_text("utf-8")
    calls, ledger = _ledgers(folder, protocol)
    stage = f"turn-{turn:03d}"
    path = folder / (stage + ".json")
    if path.exists():
        return read(path)

    def left():
        if deadline - time.time() < 1:
            raise RuntimeError("Stage wall time exhausted before native dispatch")
        return min(180, deadline - time.time())

    tools = NodePatchTools(folder / "source-tools", source, protocol["case"], left())
    previous = read(folder / f"turn-{turn - 1:03d}.json") if turn else None
    if turn:
        if not previous.get("patch_id") or previous.get("accepted"):
            result = {"status": "no_repair_target"}
            write_json(path, result)
            return result
        current = tools.get_patch(previous["patch_id"])
        nodes = operation(
            ledger, stage + "/nodes", current, lambda: tools.describe_nodes(current)
        )
        context = {
            "SOURCE": source,
            "current": current,
            "nodes": nodes,
            "feedback": bounded_feedback(previous),
        }
        system = protocol["repair_system"]
    else:
        description = operation(
            ledger, "describe", {"source": digest(source)}, tools.describe
        )
        context = {
            "SOURCE": source,
            "source_regions": description,
            "target_function": protocol["case"],
            "trace": protocol["trace"],
        }
        system = protocol["system"]
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ]
    used = _usage(calls)
    request_protocol = {
        **protocol,
        "parameters": {**protocol["parameters"], "max_tokens": 2048 if turn else 3072},
    }
    reply = request(
        messages, request_protocol, calls, stage, used, min(deadline, time.time() + 300)
    )
    _usage(calls)  # Unknown usage stops before any further native dispatch.
    choice = reply["choices"][0]
    try:
        if turn:
            action = node_edits.parse_action(
                choice["message"].get("content") or "",
                finish_reason=choice.get("finish_reason"),
            )
        else:
            if choice.get("finish_reason") != "stop":
                raise ValueError("Truncated model response")
            action = pilot.parse_action(choice["message"].get("content") or "")
            if action["action"] not in {"hypothesis", "finish"}:
                raise ValueError("Initial call requires hypothesis or finish")
    except (ValueError, TypeError) as error:
        result = {"status": "invalid_action", "error": str(error)}
    else:
        if action["action"] == "finish":
            result = {"status": "model_finished", "reason": action["reason"]}
        else:
            if turn:
                tools.timeout = left()
                validation = operation(
                    ledger,
                    stage + "/validate",
                    action,
                    lambda: tools.validate_nodes(current, nodes, action),
                )
                if not validation.get("structural_validated"):
                    result = {**validation, "patch_id": previous["patch_id"]}
                    write_json(path, result)
                    return result
                patch = validation["updated_request"]
            else:
                patch = {
                    k: v for k, v in action.items() if k not in {"action", "explanation"}
                }
            tools.timeout = left()
            result = operation(
                ledger, stage + "/hypothesis", patch, lambda: tools.hypothesis(patch)
            )
            if (
                result.get("executed") is True
                and result.get("status") == "no_counterexample"
            ):
                # Preserve the passed exact patch even if the full gate times out.
                # An uncertain promotion remains in the tool ledger and is never reissued.
                write_json(folder / (stage + "-early.json"), result)
                if deadline - time.time() < 30:
                    result = {**result, "promotion": "time_budget_exhausted"}
                else:
                    promoted = operation(
                        ledger,
                        stage + "/promote",
                        {"patch_id": result["patch_id"]},
                        lambda: tools.promote(
                            result["patch_id"],
                            folder / (stage + "-full"),
                            protocol,
                            timeout=min(900, deadline - time.time()),
                        ),
                    )
                    result = {
                        **result,
                        "full": promoted,
                        "accepted": promoted.get("accepted") is True,
                    }
    write_json(path, result)
    return result


def _validate(output):
    manifest = read(output / "catalog-night.json")
    if (
        manifest["sha256"] != identity({k: v for k, v in manifest.items() if k != "sha256"})
        or manifest["helpers"] != hashes()
        or manifest["implementation"] != implementation_hash()
        or manifest["budget_sha256"] != identity(read(output / "budgets-before.json"))
    ):
        raise RuntimeError("Frozen campaign source/helpers/budgets changed")
    for task in manifest["tasks"]:
        folder = output / task["directory"]
        protocol = read(folder / "protocol.json")
        source_sha = digest((folder / "source.cpp").read_text("utf-8"))
        if (
            not folder.resolve().is_relative_to(output)
            or identity(protocol) != task["protocol_sha256"]
            or source_sha != protocol["source_sha256"]
        ):
            raise RuntimeError("Frozen case protocol/source changed")
    return manifest


def run(output, max_tasks=None):
    """Run coverage before repairs. max_tasks pauses after that many new stages."""
    output = Path(output).resolve()
    with old.lock(output):
        manifest = _validate(output)
        state = read(output / "state.json")
        state.update(status="running", started_at=state.get("started_at", time.time()))
        deadline = state["started_at"] + manifest["seconds"] - 20  # Cleanup allowance.
        write_json(output / "state.json", state)
        completed = 0
        try:
            for turn in range(3):
                for index, task in enumerate(manifest["tasks"]):
                    folder = output / task["directory"]
                    case_state = read(folder / "state.json")
                    if (
                        task["calls"] <= turn
                        or case_state["status"] == "quarantined"
                        or (folder / f"turn-{turn:03d}.json").exists()
                    ):
                        continue
                    if turn and not (folder / f"turn-{turn - 1:03d}.json").exists():
                        continue
                    if (
                        (output / "STOP").exists()
                        or deadline - time.time() < 30
                        or (max_tasks is not None and completed >= max_tasks)
                    ):
                        state.update(status="paused", stop_reason="time_stop_or_stage_cap")
                        write_json(output / "state.json", state)
                        return state
                    protocol = read(folder / "protocol.json")
                    health(protocol, deadline)
                    state.update(case=task["case"], turn=turn)
                    write_json(output / "state.json", state)
                    case_state.update(status="running", turn=turn)
                    write_json(folder / "state.json", case_state)
                    try:
                        share = protocol["seconds"]
                        if turn == 0:
                            pending = sum(
                                t["calls"] > 0
                                and not (output / t["directory"] / "turn-000.json").exists()
                                for t in manifest["tasks"][index:]
                            )
                            share = min(share, (deadline - time.time()) / max(1, pending))
                        result = run_stage(
                            folder, protocol, turn, min(deadline, time.time() + share)
                        )
                    except Exception as error:
                        case_state.update(
                            status="quarantined",
                            error=str(error),
                            reason="case_dispatch_incomplete_audit_required",
                        )
                        write_json(folder / "state.json", case_state)
                        health(protocol, deadline)  # Shared infrastructure failure stops.
                    else:
                        case_state.update(
                            status="covered" if turn == 0 else "repaired",
                            last_result=result.get("status"),
                        )
                        write_json(folder / "state.json", case_state)
                    completed += 1
            state.update(status="finished")
        except Exception as error:
            state.update(status="needs_attention", error=str(error))
            write_json(output / "state.json", state)
            raise
        write_json(output / "state.json", state)
        return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--budget-snapshot", type=Path)
    parser.add_argument("--runtime-snapshot", type=Path)
    parser.add_argument("--max-tasks", type=int)
    args = parser.parse_args()
    if args.action == "prepare":
        if args.budget_snapshot is None:
            parser.error("prepare requires --budget-snapshot from catalog_history.snapshot")
        prepare(
            args.output,
            read(args.budget_snapshot),
            read(args.runtime_snapshot) if args.runtime_snapshot else None,
        )
    else:
        run(args.output, max_tasks=args.max_tasks)


if __name__ == "__main__":
    main()
