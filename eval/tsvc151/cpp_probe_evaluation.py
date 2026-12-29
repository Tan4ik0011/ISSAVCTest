"""Read-only adjudication of pilot transport versus actual native checks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from eval.tsvc151.experiment_agent import terminal_receipt


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def evaluate(root):
    root = Path(root).resolve()
    manifest = read(root / "pilot.json")
    rows = []
    for task in manifest["tasks"]:
        folder = (root / task["directory"]).resolve()
        if not folder.is_relative_to(root):
            raise ValueError("Pilot task outside its directory")
        state = read(folder / "state.json")
        if state["status"] == "finished":
            terminal_receipt(folder, verify=True)
        results = (
            read(folder / "results.json") if (folder / "results.json").exists() else []
        )
        proposals = [r for r in results if r["action"] == "candidate"]
        actual = []
        for result in proposals:
            turn = folder / f"turn-{result['turn']:03d}"
            value = result["result"]
            status = value.get("status")
            if not result.get("dispatched") or status in {
                "generated_transport_failure",
                "invalid_action",
                "invalid_tool_request",
                "unchanged_source",
            }:
                continue
            if (turn / "candidate.cpp").is_file() and (
                turn / "native/summary.json"
            ).is_file():
                actual.append(result)
        # Positive runtime evidence, not an inference from absence of compile_error.
        compiled = [
            r
            for r in actual
            if r["result"].get("public_passed")
            or r["result"].get("status")
            in {"public_correctness_failed", "closed_correctness_failed"}
        ]
        numeric = [
            r
            for r in actual
            if r["result"].get("public_passed") and r["result"].get("closed_passed")
        ]
        probes = [
            r
            for r in results
            if r["action"] == "hypothesis"
            and r["result"].get("executed") is True
            and r["result"].get("status") in {"counterexample", "no_counterexample"}
        ]
        rows.append(
            {
                "case": task["case"],
                "state": state["status"],
                "executed_probes": len(probes),
                "candidate_proposals": len(proposals),
                "native_candidate_checks": len(actual),
                "compiled_candidate_checks": len(compiled),
                "numeric_passes": len(numeric),
                "accepted": any(r["result"].get("accepted") for r in numeric),
                "stop_reason": state.get("stop_reason"),
            }
        )
    finished = sum(r["state"] == "finished" for r in rows)
    ready = sum(r["executed_probes"] > 0 and r["native_candidate_checks"] > 0 for r in rows)
    return {
        "cases": rows,
        "finished": finished,
        "total": len(rows),
        "reached_real_native_check_after_probe": ready,
        "mechanical_gate_passed": finished == len(rows) and ready >= 4,
        "ready_for_larger_study": False,
        "required": "Separate semantic review of hypothesis relevance and its use. "
        "Dispatch of malformed code is not a full native check.",
        "no_raw_results_changed": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    print(json.dumps(evaluate(parser.parse_args().output)), flush=True)
