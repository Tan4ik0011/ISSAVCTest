"""Three predeclared matrix controls using the shared extended provider registry."""

from __future__ import annotations

import argparse
import shutil
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151.matrix_schedule_search_v2 import propose
from eval.tsvc151.repair_patch_tools import RepairPatchTools, helper_hashes
from eval.tsvc151.source_patch_tools import file_sha

CASES = ("s256", "s126", "s2102")
MODULES = (
    "matrix_schedule_control.py",
    "matrix_schedule_expanded.py",
    "matrix_schedule_domains.py",
    "matrix_schedule_search.py",
    "matrix_schedule_repeated.py",
    "matrix_schedule_induction.py",
    "matrix_schedule_fill.py",
    "matrix_schedule_search_v2.py",
)


def run(output: Path, case: str):
    output = output.resolve()
    output.relative_to(ROOT.resolve())
    if case not in CASES:
        raise ValueError("Case outside predeclared controls")
    folder = output / case
    if folder.exists():
        raise ValueError("No automatic redispatch; audit existing artifacts")
    source_path = ROOT / "eval/tsvc151/sources" / f"{case}.cpp"
    source = source_path.read_text(encoding="utf-8")
    files = [Path(__file__), *(Path(__file__).with_name(name) for name in MODULES)]
    protocol = {
        "case": case,
        "type": "manual_matrix_continuation_control_v1",
        "model_calls": 0,
        "model_tokens": 0,
        "predeclared_new_controls": list(CASES),
        "cohort_denominator": 33,
        "implementation": implementation_hash(),
        "helpers": helper_hashes(),
        "code_hashes": {p.name: file_sha(p) for p in files},
        "source_sha256": digest(source),
        "mode": "strict",
        "max_early_experiments": 1,
        "max_full_checks": 1,
        "claim": "Manual provider expansion, separate from model performance",
    }
    folder.mkdir(parents=True)
    write_json(folder / "protocol.json", protocol)
    snapshot = folder / "implementation"
    snapshot.mkdir()
    for path in files:
        shutil.copyfile(path, snapshot / path.name)
    (folder / "source.cpp").write_bytes(source.encode())
    started = time.monotonic()
    result = {"case": case, "model_calls": 0, "model_tokens": 0}
    try:
        if {p.name: file_sha(p) for p in files} != protocol["code_hashes"]:
            raise ValueError("Implementation changed while freezing")
        tools = RepairPatchTools(folder / "repair-tools", source, case, timeout=240)
        description = tools.describe()
        proposals = propose(source, description)
        write_json(folder / "proposal.json", proposals)
        result["supported"] = proposals["supported"]
        if proposals["supported"]:
            if len(proposals["proposals"]) != 1:
                raise ValueError("This control protocol has budget for one proposal only")
            item = proposals["proposals"][0]
            result["proposal_id"] = item["proposal_id"]
            early = tools.hypothesis(item["request"])
            result["early"] = early
            write_json(folder / "progress.json", result)
            if early.get("status") == "no_counterexample" and early.get("executed") is True:
                result["full"] = tools.promote(
                    early["patch_id"], folder / "full", protocol, timeout=1200
                )
        else:
            result["unsupported_reason"] = proposals["unsupported_reason"]
        result["status"] = "finished"
    except Exception as exc:
        result["status"] = "stand_error_or_uncertain_dispatch"
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        result["wall_seconds"] = time.monotonic() - started
        write_json(folder / "result.json", result)
    full = result.get("full", {})
    return {
        "case": case,
        "early": result.get("early", {}).get("status"),
        "correct": full.get("public_passed") and full.get("closed_passed"),
        "speed": full.get("speed"),
        "wall_seconds": result["wall_seconds"],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=CASES, required=True)
    args = parser.parse_args()
    print(run(args.output, args.case))
