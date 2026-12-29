"""One separately charged native diagnostic; no model calls or candidate promotion."""

import argparse
import shutil
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import trace_repair_pilot as base
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_patch_tools import RepairPatchTools

PARENT = ROOT / "work/node-repair-s124-20261112/run-feedback-v2"


def run(output):
    from eval.tsvc151.write_trace_tools import WriteTraceTools, helper_hashes

    output = Path(output).resolve()
    with base.old.lock(ROOT / "work/value-trace-coordination"):
        if output.exists() or not output.is_relative_to(ROOT):
            raise ValueError("Use a fresh diagnostic folder; never repeat unknown work")
        base.old.terminal_receipt(PARENT, verify=True)
        prior, _ = base.historical_usage()
        source = (PARENT / "source.cpp").read_text(encoding="utf-8")
        current = base.read(PARENT / "results.json")[-1]["proposal"]
        tools = RepairPatchTools(PARENT / "repair-tools", source, base.CASE)
        assert tools.get_patch(current["patch_id"]) == current
        failure = tools.get_result(current["patch_id"])
        recipe = failure["counterexample"]["input_recipe"]
        candidate = (
            PARENT / "repair-tools/patches" / current["patch_id"] / "candidate.cpp"
        ).read_text(encoding="utf-8")
        parent = base.read(PARENT / "protocol.json")
        assert parent["implementation"] == implementation_hash()
        protocol = {
            "version": base.VERSION,
            "variant": "first-write-native-diagnostic-v1",
            "case": base.CASE,
            "implementation": implementation_hash(),
            "source_sha256": base.previous.digest(source),
            "candidate_sha256": current["candidate_sha256"],
            "parent": str(PARENT),
            "parent_proposal": current,
            "input_recipe": recipe,
            "context_tokens": 24576,
            "calls": 0,
            "tokens": 0,
            "candidates": 0,
            "lookups": 0,
            "compilation_requests": 1,
            "experiments": 1,
            "seconds": 240,
            "carried_task_usage": prior,
            "model": parent["model"],
            "helpers": {
                "eval/tsvc151/" + name: sha for name, sha in helper_hashes().items()
            },
            "accounting": (
                "One native first-write diagnostic; all compiler/runtime and experiment "
                "costs retained; no model calls, no candidate edits or promotion."
            ),
        }
        protocol["helpers"]["eval/tsvc151/write_trace_pilot.py"] = base.file_sha(__file__)
        output.mkdir(parents=True)
        (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
        write_json(output / "protocol.json", protocol)
        CallLedger(output / "calls.sqlite3", binding=base.identity(protocol), limit=1)
        native = CallLedger(
            output / "tools.sqlite3", binding=base.identity(protocol), limit=1
        )
        registry = base.read(base.REGISTRY)
        registry["runs"].append(
            {"path": str(output), "protocol_sha256": base.identity(protocol)}
        )
        write_json(base.REGISTRY, registry)
        for name in protocol["helpers"]:
            path = output / "implementation" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        state = {
            "status": "running",
            "started_at": time.time(),
            "model_calls": 0,
            "tokens": 0,
            "counters": {**dict.fromkeys(base.COUNTERS, 0), "compilation_requests": 1},
        }
        write_json(output / "state.json", state)
        try:
            result = base._once(
                native,
                "write-observation",
                {"candidate_sha256": current["candidate_sha256"], "recipe": recipe},
                lambda: WriteTraceTools(
                    output / "trace", source, candidate, base.CASE, timeout=240
                ).trace(recipe),
            )
            write_json(output / "diagnostic-result.json", result)
            state["counters"]["experiments"] = result.get("experiments_executed", 0)
            state.update(
                status="finished",
                diagnostic_status=result["status"],
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(
                status="needs_attention",
                error=str(error),
                seconds=time.time() - state["started_at"],
            )
            write_json(output / "state.json", state)
            raise
        write_json(output / "state.json", state)
        base.old.terminal_receipt(output)
        return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(run(args.output))
