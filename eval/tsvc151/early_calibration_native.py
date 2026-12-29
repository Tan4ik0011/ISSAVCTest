"""Full existing verification of unrelated calibration kernels, runner only."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.benchmarker import BenchmarkStageError
from Backend.candidate_patch import apply_response, digest
from Backend.generated_runner import run_generated_job
from Backend.generation_client import GenerationClient
from eval.tsvc151.baseline import _engine


def run(output, baseline=False):
    if os.name != "posix" or os.environ.get("LLM_ENABLED") != "0":
        raise RuntimeError("Use isolated runner")
    source = (output / "source.cpp").read_text("utf-8")
    candidate = source
    try:
        if not baseline:
            reply = json.loads((output / "reply.json").read_text("utf-8"))
            parsed = GenerationClient.parse_cpp(reply, original=source)
            candidate = apply_response(source, parsed.function, parsed.headers)
            (output / "candidate.cpp").write_bytes(candidate.encode())
        result = run_generated_job(
            _engine(), source, candidate, verification_profile="standard"
        )
    except (ValueError, BenchmarkStageError) as error:
        if baseline:
            raise
        summary = {
            "status": (
                "generated_compile_failure"
                if "compilation failed" in str(error)
                else "calibration_candidate_rejected"
            ),
            "validation_passed": False,
            "accepted": False,
            "error": {"type": type(error).__name__, "message": str(error)},
            "source_sha256": digest(source),
        }
        write_json(output / "native-result.json", summary)
        return summary
    write_json(output / ("baseline-raw.json" if baseline else "candidate-raw.json"), result)
    passed = result.get("validation_passed") is True
    if baseline:
        summary = {"passed": passed, "source_sha256": digest(source)}
        write_json(
            output / "source-measurement.json",
            {
                "source_sha256": digest(source),
                "unit": "microseconds",
                "timings": [
                    {
                        k: row[k]
                        for k in ("config", "original_median_us", "sample_count")
                        if k in row
                    }
                    for row in result.get("results", [])
                ],
            },
        )
        write_json(output / "baseline-result.json", summary)
    else:
        summary = {
            "status": "calibration_correct" if passed else "calibration_incorrect",
            "validation_passed": passed,
            "accepted": False,
            "source_sha256": digest(source),
            "candidate_sha256": digest(candidate),
            "failure_stage": result.get("failure_stage"),
            "failures": [
                {
                    key: case.get(key)
                    for key in (
                        "case_id",
                        "arguments",
                        "counterexample",
                        "error",
                        "mismatches",
                    )
                }
                for row in result.get("sanitizers", []) + result.get("results", [])
                for case in row.get("cases", [])
                if not case.get("valid", True)
            ][:6],
            "execution_failure": result.get("execution_failure"),
            "scope": "Unrelated functional preflight; no TSVC acceleration result",
        }
        write_json(output / "native-result.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    run(args.output, args.baseline)
