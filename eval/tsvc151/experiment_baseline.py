"""Runner-only source/source checks and actual initial source timings."""

from __future__ import annotations

import argparse
import importlib
import os
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.generated_tsvc import run_tsvc_job
from Backend.tsvc_context import contract
from eval.tsvc151.baseline import _engine


def run(output):
    if os.name != "posix":
        raise RuntimeError("Use the isolated Linux runner")
    baseline = importlib.import_module("work.qwen9b-tsvc2-30-20261110.native_case")
    ready = baseline.baseline(output)
    if not ready["passed"]:
        return ready
    source = (output / "source.cpp").read_text(encoding="utf-8")
    measured = run_tsvc_job(
        _engine(), source, source, contract(source), measure_performance=True
    )
    write_json(output / "source-measurement-raw.json", measured)
    write_json(
        output / "source-measurement.json",
        {
            "source_sha256": digest(source),
            "timings": [
                {
                    k: row[k]
                    for k in ("config", "original", "sample_count", "valid")
                    if k in row
                }
                for row in measured.get("results", [])
            ],
            "scope": "source versus itself; initial timing, not acceleration evidence",
            "unit": "microseconds per function call",
        },
    )
    ready["passed"] = bool(measured.get("validation_passed"))
    write_json(output / "baseline-result.json", ready)
    return ready


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    run(parser.parse_args().output)
