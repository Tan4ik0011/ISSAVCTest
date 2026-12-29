"""One strict comparison, using the unchanged timed-ELF measurement harness."""

import argparse
import importlib
import json
from pathlib import Path
from unittest.mock import patch

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest, validate_candidate
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval import triz_s1115_ablation as instrument
from eval.tsvc151 import matrix_schedule_search_v4 as generator
from eval.tsvc151.matrix33_campaign import cohort
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import file_sha


def main():
    if not Path("/.dockerenv").is_file():
        raise RuntimeError("Use the isolated benchmark-runner")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    row = next(c for c in cohort() if c["id"] == args.case)
    name = row["id"]
    source = (ROOT / row["source"]).read_text(encoding="utf-8")
    if digest(source) != row["source_sha256"]:
        raise ValueError("Pinned source changed")
    out = args.output.resolve()
    out.relative_to((ROOT / "work").resolve())
    out.mkdir(exist_ok=False)
    desc = describe_source(source)
    proposals = generator.propose(source, desc)["proposals"]
    if len(proposals) != 1:
        raise ValueError("Protocol requires one deterministic candidate")
    item = proposals[0]
    candidate = materialize(source, desc, item["request"])
    for side, code in (("source", source), ("candidate", candidate)):
        (out / f"{side}.cpp").write_bytes(code.encode())
    binding = {
        "mode": "strict",
        "case": name,
        "source_sha256": digest(source),
        "candidate_sha256": digest(candidate),
        "implementation": implementation_hash(),
        "generator": generator.helper_hashes(),
        "measurement_harness": file_sha(Path(instrument.__file__)),
        "driver": file_sha(Path(__file__)),
        "proposal": item,
        "model_calls": 0,
    }
    write_json(out / "protocol.json", binding)
    verifier = importlib.import_module(instrument.VERIFIER_MODULE)
    replay = verifier.REPLAY
    steps = verifier.Receipts(out, binding)
    steps.step("policy", lambda: {"diagnostics": validate_candidate(source, candidate)})
    engine = instrument._engine()
    engine.configs = instrument._configs("standard")
    steps.step("runtime", lambda: instrument.runtime_identity(engine))
    public = steps.step("public", lambda: replay.PUBLIC.audit(source, candidate))
    replay.validate_public(binding, public)
    summary = {"public_passed": public["passed"]}
    if public["passed"]:
        closed = steps.step(
            "closed", lambda: replay.closed_check(engine, source, candidate, "strict")
        )
        summary["closed_passed"] = closed["passed"]
        if closed["passed"]:
            symbols = {
                side: f"_ZN{len(side)}{side}{len(name)}{name}EiPv"
                for side in ("reference", "candidate")
            }
            phases = []
            with patch.dict(instrument.SYMBOLS, symbols):
                for phase in (1, 0):

                    def measure(p=phase):
                        return instrument._timing(engine, binding, source, candidate, p)

                    phases.append(steps.step(f"phase{phase}", measure))
                summary["emission"] = instrument._emission(phases, "standard")
            summary["speed"] = replay.compare_timings(*phases)
            summary["timings"] = {p["phase"]: verifier.timing_rows(p) for p in phases}
    steps.step("summary", lambda: summary)
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
