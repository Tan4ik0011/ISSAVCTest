"""Small manual schedule controls, kept distinct from model optimization results."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151.matrix_schedule_control import propose
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_patch_tools import file_sha

CASES = ("s231", "s1119", "s1115")


def run(output: Path, case: str):
    output = output.resolve()
    output.relative_to(ROOT.resolve())
    folder = output / case
    if folder.exists():
        raise ValueError("Existing dispatch is never repeated automatically")
    folder.mkdir(parents=True)
    source_path = ROOT / "eval/tsvc151/sources" / f"{case}.cpp"
    source = source_path.read_text(encoding="utf-8")
    protocol = {
        "case_id": case,
        "type": "manual_structural_schedule_control",
        "selected_controls_before_measurement": list(CASES),
        "model_calls": 0,
        "model_tokens": 0,
        "implementation": implementation_hash(),
        "generator_sha256": file_sha(
            Path(__file__).with_name("matrix_schedule_control.py")
        ),
        "source_sha256": file_sha(source_path),
        "strict": True,
        "max_early_experiments": 1,
        "max_full_checks": 1,
        "claim": "Manual controls only; no model success or whole-cohort claim",
    }
    write_json(folder / "protocol.json", protocol)
    started = time.monotonic()
    tools = RepairPatchTools(folder / "repair-tools", source, case, timeout=240)
    result = {"case_id": case, "model_calls": 0, "model_tokens": 0}
    try:
        description = tools.describe()
        proposal = propose(source, description)
        write_json(folder / "proposal.json", proposal)
        result["supported"] = proposal["supported"]
        if proposal["supported"]:
            early = tools.hypothesis(proposal["proposals"][0]["request"])
            result["early"] = early
            write_json(folder / "progress.json", result)
            if early.get("status") == "no_counterexample" and early.get("executed") is True:
                result["full"] = tools.promote(
                    early["patch_id"], folder / "full", protocol, timeout=1200
                )
        else:
            result["unsupported_reason"] = proposal["unsupported_reason"]
    except Exception as exc:
        result["stand_error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        result["wall_seconds"] = time.monotonic() - started
        write_json(folder / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=CASES, required=True)
    args = parser.parse_args()
    print(run(args.output, args.case))
