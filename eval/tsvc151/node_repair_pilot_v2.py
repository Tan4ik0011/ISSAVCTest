"""Explicit failed-edit feedback; bounded follow-up without changing the v1 protocol."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import node_repair_pilot as pilot
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_patch_tools import RepairPatchTools

PARENT = ROOT / "work/node-repair-s124-20261112/run"
CAPS = {
    **pilot.CAPS,
    "calls": 26,
    "compilation_requests": 23,
    "tokens": 225600,
    "seconds": 6300,
}
ALLOWANCE = {
    **pilot.ALLOWANCE,
    "calls": 3,
    "compilation_requests": 3,
    "experiments": 3,
    "tokens": 24000,
    "seconds": 900,
}
_HASHES, _MESSAGES = pilot.hashes, pilot.messages
SYSTEM = (
    pilot.SYSTEM
    + """
An edit's code REPLACES ONLY its selected expression/statement. It does not replace
any enclosing or adjacent code. Rejected actions leave CURRENT completely unchanged.
previous_failed_edit shows your last rejected action, selected CURRENT text and
proposed replacement. Compare that actual replacement with the reported rejection;
do not repeat it unchanged. Your explanation is not evidence that the code changed.
"""
)


def hashes():
    return {
        **_HASHES(),
        "eval/tsvc151/node_repair_pilot_v2.py": pilot.base.file_sha(__file__),
    }


def previous_failed_edit(folder, current):
    """Read only the paid response bound to this exact unchanged candidate."""
    path = Path(folder).resolve() / "calls.sqlite3"
    if not path.is_relative_to(ROOT.resolve()) or not path.is_file():
        raise ValueError("Missing bound model ledger for edit feedback")
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute(
            "SELECT request,response FROM calls WHERE status='success' "
            "ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    payload, reply = json.loads(row[0]), json.loads(row[1])
    packet = json.loads(payload["messages"][-1]["content"])
    if any(
        packet["catalog_binding"].get(key) != current[key]
        for key in ("patch_id", "candidate_sha256")
    ):
        return None
    choice = reply["choices"][0]
    try:
        action = pilot.node_edits.parse_action(
            choice["message"].get("content") or "",
            finish_reason=choice.get("finish_reason"),
        )
    except (ValueError, TypeError):
        return {
            "raw_response": choice["message"].get("content") or "",
            "applied": False,
            "scope": "Rejected model output; no code was applied",
        }
    selected = {t["target_id"]: t for t in packet["editable_targets"]}
    edits = [
        {
            "target_id": e["target_id"],
            "selected_current_code": selected.get(e["target_id"], {}).get("code"),
            "proposed_code": e["code"],
        }
        for e in action.get("edits", [])
    ]
    return {
        "action": action["action"],
        "edits": edits,
        "applied": False,
        "scope": "These are attempted replacements; CURRENT remains unchanged",
    }


def messages(context, current, catalog, failure, remaining):
    context = dict(context)
    folder = context.pop("execution_artifact_folder")
    result = _MESSAGES(context, current, catalog, failure, remaining)
    if failure.get("status") in {"node_rejected", "invalid_tool_request", "invalid_action"}:
        packet = json.loads(result[-1]["content"])
        packet["previous_failed_edit"] = previous_failed_edit(folder, current)
        result[-1]["content"] = json.dumps(
            packet, ensure_ascii=False, separators=(",", ":")
        )
    return result


def configure():
    pilot.CAPS, pilot.ALLOWANCE = dict(CAPS), dict(ALLOWANCE)
    pilot.PARENT, pilot.SYSTEM, pilot.hashes, pilot.messages = (
        PARENT,
        SYSTEM,
        hashes,
        messages,
    )


def prepare(output):
    configure()
    output = Path(output).resolve()
    with pilot.base.old.lock(ROOT / "work/value-trace-coordination"):
        if output.exists() or not output.is_relative_to(ROOT):
            raise ValueError("Use a fresh follow-up directory")
        pilot.base.old.terminal_receipt(PARENT, verify=True)
        parent = pilot.base.read(PARENT / "protocol.json")
        if parent["implementation"] != implementation_hash():
            raise ValueError("Core verification changed")
        current = pilot.base.read(PARENT / "results.json")[-1]["proposal"]
        source = (PARENT / "source.cpp").read_text(encoding="utf-8")
        tools = RepairPatchTools(PARENT / "repair-tools", source, pilot.base.CASE)
        if tools.get_patch(current["patch_id"]) != current:
            raise ValueError("Current saved patch differs")
        prior, direct = pilot.base.historical_usage()
        limits = pilot.trial_limits(prior)
        budgets = pilot.base.http_json("http://127.0.0.1:8002/api/tsvc151")
        row = next(r for r in budgets["cases"] if r["id"] == pilot.base.CASE)
        if (
            row.get("budget_history_status") != "available"
            or row["remaining_requests"] - direct < limits["calls"]
            or limits["seconds"] < 20
            or min(
                limits[k]
                for k in ("calls", "compilation_requests", "experiments", "candidates")
            )
            < 1
        ):
            raise ValueError("Insufficient global historical budget")
        prefix = pilot.base.read(pilot.base.REGISTRY)["runs"]
        context = pilot.base.read(PARENT / "context.json")
        context["execution_artifact_folder"] = str(output)
        protocol = {
            "version": pilot.base.VERSION,
            "variant": "node-edit-explicit-rejection-feedback-v2",
            "case": pilot.base.CASE,
            "helpers": hashes(),
            "implementation": implementation_hash(),
            "source_sha256": parent["source_sha256"],
            "model": parent["model"],
            "model_path": parent["model_path"],
            "context_tokens": 24576,
            "parameters": parent["parameters"],
            **limits,
            "ast_requests": 7,
            "tool_dispatch_limit": 11,
            "task_caps": CAPS,
            "additional_allowance": ALLOWANCE,
            "carried_task_usage": prior,
            "system": SYSTEM,
            "parent": str(PARENT),
            "parent_proposal": current,
            "parent_terminal_sha256": pilot.base.file_sha(PARENT / "terminal.json"),
            "runtime_receipt": parent["runtime_receipt"],
            "history_prefix": prefix,
            "history_terminals": {
                e["path"]: pilot.base.file_sha(Path(e["path"]) / "terminal.json")
                for e in prefix
            },
            "accounting": (
                "Separate feedback-fix follow-up: at most3 additional paid model calls, "
                "3 compiler checks,3 experiments,2 full checks,24000tokens,900seconds. "
                "All v1/older costs retained, no retries. Exposes actual previous rejected "
                "selection/replacement instead of its error alone; "
                "no manual code correction."
            ),
        }
        output.mkdir(parents=True)
        (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
        write_json(output / "context.json", context)
        protocol["context_sha256"] = pilot.base.file_sha(output / "context.json")
        for rel in (Path("description"), Path("patches") / current["patch_id"]):
            shutil.copytree(PARENT / "repair-tools" / rel, output / "repair-tools" / rel)
        write_json(output / "protocol.json", protocol)
        write_json(output / "state.json", {"status": "prepared"})
        for name, limit in (
            ("calls", limits["calls"]),
            ("tools", protocol["tool_dispatch_limit"]),
        ):
            CallLedger(
                output / (name + ".sqlite3"),
                binding=pilot.base.identity(protocol),
                limit=limit,
            )
        write_json(
            pilot.base.REGISTRY,
            {
                "version": 1,
                "runs": prefix
                + [{"path": str(output), "protocol_sha256": pilot.base.identity(protocol)}],
            },
        )
        for name in protocol["helpers"]:
            target = output / "implementation" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        return protocol


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        configure()
        print(json.dumps(pilot.run(args.output)))
