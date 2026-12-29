"""Bounded model/tool handshake using explicitly reused, source-bound native evidence."""

from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151.matrix_model_actions import (
    ActionRejectedError,
    build_messages,
    parse_response,
    prepare_context,
)
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_patch_tools import file_sha, identity, read
from eval.tsvc151.trace_reference_repair import request


def evidence(folder: Path, context: dict, proposal_id: str) -> dict:
    """Validate receipts and exact bytes before returning requested cached results."""
    item = next(p for p in context["proposals"] if p["proposal_id"] == proposal_id)
    trial = read(folder / "result.json")
    if trial.get("proposal_id") != proposal_id:
        raise ValueError("Saved experiment belongs to a different proposal")
    full = folder / "full"
    native = read(full / "native-result.json")
    receipt = read(full / "native-result.receipt.json")
    summary = read(full / "native/summary.json")
    summary_receipt = read(full / "native/summary.receipt.json")
    if (
        receipt.get("result_sha256") != identity(native)
        or receipt.get("binding") != native.get("binding")
        or summary_receipt.get("result_sha256") != identity(summary)
        or not isinstance(summary_receipt.get("binding"), dict)
        or summary_receipt["binding"]
        != {k: summary.get(k) for k in summary_receipt["binding"]}
    ):
        raise ValueError("Native evidence receipt changed")
    for name, expected in (
        ("source_sha256", context["source_sha256"]),
        ("candidate_sha256", item["candidate_sha256"]),
        ("implementation_sha256", implementation_hash()),
    ):
        if native["binding"].get(name) != expected or summary.get(name) != expected:
            raise ValueError("Native evidence binding changed: " + name)
    if native.get("mode") != "strict" or summary.get("mode") != "strict":
        raise ValueError("Require unchanged strict numerical verification")
    if (
        file_sha(full / "source.cpp") != context["source_sha256"]
        or file_sha(full / "candidate.cpp") != item["candidate_sha256"]
    ):
        raise ValueError("Saved candidate/source bytes changed")
    source = (folder / "source.cpp").read_text(encoding="utf-8")
    tools = RepairPatchTools(folder / "repair-tools", source, context["case"])
    patch = tools.get_patch(trial["early"]["patch_id"])
    if (
        identity(patch["request"]) != proposal_id
        or patch["candidate_sha256"] != item["candidate_sha256"]
    ):
        raise ValueError("Promoted patch does not match the proposed experiment")
    promoted = trial["full"]
    if (
        any(promoted.get(k) != v for k, v in native.items())
        or promoted.get("patch_id") != trial["early"]["patch_id"]
        or promoted.get("exact_probe_candidate_reused") is not True
    ):
        raise ValueError("Saved promotion disagrees with native result")
    review = read(folder / "review.json")
    if (
        review.get("source_sha256") != context["source_sha256"]
        or review.get("candidate_sha256") != item["candidate_sha256"]
    ):
        raise ValueError("Manual review belongs to other bytes")
    for compiler, sha in review.get("assembly_sha256", {}).items():
        if file_sha(full / (compiler + ".s")) != sha:
            raise ValueError("Reviewed target assembly changed")
    return {
        "proposal_id": proposal_id,
        "source_sha256": context["source_sha256"],
        "candidate_sha256": item["candidate_sha256"],
        "receipt_validated": True,
        "requested_in_this_run": True,
        "compiled": trial["early"].get("compiled") is True,
        "public_passed": native.get("public_passed"),
        "closed_passed": native.get("closed_passed"),
        "useful_simd": any(v is True for v in review.get("useful_simd", {}).values()),
        "manual_review_accepted": review.get("source_semantics")
        == "accepted_under_existing_strict_TSVC_contract",
        "speed": native.get("speed"),
        "timings": native.get("timings"),
        "status": "reused_exact_verified_native_result",
    }


def run(root: Path, case: str = "s256"):
    root = root.resolve()
    root.relative_to(ROOT.resolve())
    control = root / case
    folder = root / "model" / case
    if folder.exists():
        raise ValueError("Existing model dispatch never repeats automatically")
    history = read(root / "history-before-model.json")["cases"][case]
    if history["quarantined"] or history["remaining_requests"] < 3:
        raise ValueError("Historical budget cannot fund this three-call pilot")
    source = (control / "source.cpp").read_text(encoding="utf-8")
    description = RepairPatchTools(control / "repair-tools", source, case).describe()
    context = prepare_context(source, description, read(control / "proposal.json"))
    # Validate evidence before freezing; keep measurements out of the first prompt.
    evidence(control, context, context["proposals"][0]["proposal_id"])
    files = (
        "result.json",
        "proposal.json",
        "review.json",
        "full/native-result.json",
        "full/native-result.receipt.json",
        "full/native/summary.json",
        "full/native/summary.receipt.json",
        "full/source.cpp",
        "full/candidate.cpp",
    )
    prior = read(ROOT / "work/matrix-controls-20261113/model/s231/protocol.json")
    protocol = {
        "case": case,
        "type": "matrix_tool_handshake_reused_evidence_v1",
        "model": prior["model"],
        "model_path": prior["model_path"],
        "context_tokens": 24576,
        "calls": 3,
        "tokens": 12000,
        "parameters": {**prior["parameters"], "max_tokens": 512},
        "historical_remaining_before": history["remaining_requests"],
        "source_sha256": context["source_sha256"],
        "context_id": context["context_id"],
        "code_hashes": {
            p.name: file_sha(p)
            for p in (Path(__file__), Path(__file__).with_name("matrix_model_actions.py"))
        },
        "evidence_hashes": {name: file_sha(control / name) for name in files},
        "max_candidate_checks": 1,
        "max_total_tools": 1,
        "reuse_existing_native_evidence": True,
        "shared_native_cost_seconds": read(control / "result.json")["wall_seconds"],
        "scope": "Generated candidate selection; separate from synthesis or A/B study",
    }
    folder.mkdir(parents=True)
    write_json(folder / "protocol.json", protocol)
    write_json(folder / "context.json", context)
    snapshot = folder / "implementation"
    snapshot.mkdir()
    for name in protocol["code_hashes"]:
        shutil.copyfile(Path(__file__).with_name(name), snapshot / name)
    ledger = CallLedger(folder / "calls.sqlite3", binding=identity(protocol), limit=3)
    checked, events, errors = [], [], []
    used_tokens = 0
    deadline = time.time() + 180
    result = {"case": case, "status": "budget_exhausted", "selected": None}
    try:
        for step in range(3):
            if {
                name: file_sha(Path(__file__).with_name(name))
                for name in protocol["code_hashes"]
            } != protocol["code_hashes"]:
                raise ValueError("Model interaction code changed during pilot")
            budget = {
                "calls_remaining": 3 - len(ledger.rows()),
                "tokens_remaining": 12000 - used_tokens,
                "checks_remaining": 1 - len(checked),
                "total_tools_remaining": 1 - len(checked),
            }
            messages = build_messages(context, checked, budget)
            if errors:
                messages.append(
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                "last_response_rejected": errors[-1],
                                "call_already_spent": True,
                            }
                        ),
                    }
                )
            write_json(folder / f"messages-{step}.json", {"messages": messages})
            reply = request(
                messages, protocol, ledger, f"action-{step}", used_tokens, deadline
            )
            write_json(folder / f"response-{step}.json", reply)
            usage = reply.get("usage", {}).get("total_tokens")
            if type(usage) is not int or usage < 0:
                raise ValueError("Unknown actual token cost; stop without automatic retry")
            used_tokens += usage
            try:
                action = parse_response(reply, context, checked, budget)
            except ActionRejectedError as exc:
                errors.append(str(exc))
                write_json(folder / "errors.json", {"errors": errors})
                continue
            events.append(action)
            write_json(folder / "events.json", {"events": events})
            if action["action"] == "finish":
                result.update(
                    status="finished", selected=action["choice"], reason=action["reason"]
                )
                break
            if {name: file_sha(control / name) for name in files} != protocol[
                "evidence_hashes"
            ]:
                raise ValueError("Frozen evidence changed during model pilot")
            # Reservation persists before servicing the tool, including cached evidence.
            write_json(folder / "tool-reserved.json", action)
            row = evidence(control, context, action["proposal_id"])
            checked.append(row)
            write_json(folder / "checked.json", {"checked": checked})
    except Exception as exc:
        result.update(
            status="stand_error_or_uncertain_dispatch", error=f"{type(exc).__name__}: {exc}"
        )
        raise
    finally:
        rows = ledger.rows()
        result.update(
            model_calls=len(rows),
            tokens_known=used_tokens,
            model_seconds=sum(r.get("seconds") or 0 for r in rows),
            tools_serviced=len(checked),
            invalid_responses=len(errors),
            native_results_reused=len(checked),
            new_native_dispatches=0,
            shared_native_cost_seconds=protocol["shared_native_cost_seconds"],
        )
        write_json(folder / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(run(args.output))
