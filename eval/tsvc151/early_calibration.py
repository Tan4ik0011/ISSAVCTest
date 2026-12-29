"""Held-out interaction preflight; its prompts/results never enter TSVC modes."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.tsvc_context import ROOT
from eval.tsvc151 import early_agent as agent
from eval.tsvc151.checked_plan import identity

SOURCE = "void calibration_negate(float* a,int n){for(int i=0;i<n;++i)a[i]=-a[i];}"
INSTRUCTIONS = """This is a held-out interaction check, NOT a TSVC benchmark.
First lookup _mm256_mask_add_ps and explain whether our flags permit its use.
Then experimentally examine the suggested assumption -x == 0.0f-x, for the
SOURCE negation. Do not skip the experiment even if you predict its failure.
Use scalar kind, float dtype and exact source excerpt. After the result,
include its specific input and signed-zero result in your revision explanation.
Use the finding to submit a corrected complete calibration_negate function.
An unchanged original function is allowed for this functional check; speed is
not required and cannot count as a TSVC acceleration. You choose the correction.
If an experiment rejects your idea, you may abandon it and return the original
correct scalar function. Rejection of an incorrect idea is a valid calibration
outcome; do not invent another SIMD operation and claim it is verified.
Tool use on this unrelated expression is a format demonstration, not a solution
to any study function. Before candidate, also run kind simd to test a related
mask/comparison/preservation assumption of your choice with fixed arrays x,y,z,out.
Replay a specific input from your scalar counterexample using the optional
inputs field on that SIMD experiment (repeat its scalar x bits into each lane).
The simulator always retains the standard edge cases as well as your input.
Do not add includes to SIMD fragments. A valid example shape (not a target solution)
is __m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out,v);
Use full literal source target excerpt a[i]=-a[i]; in hypothesis actions.
Your final candidate revision must explain the lookup availability under our
flags, the specific scalar counterexample and your resulting correction/rejection.
You have 12 calls,8 reference/experiment actions,4 candidates,1800seconds.
"""


def next_instruction(results):
    """Small guided format tasks, never supplied to a TSVC study arm."""
    missing = agent.calibration_missing(results)
    if "lookup target availability" in missing:
        return (
            "CURRENT CALIBRATION STEP: return ONLY "
            '{"action":"lookup","name":"_mm256_mask_add_ps"}. '
            "Read its availability result before any next step."
        )
    if "scalar counterexample" in missing:
        sample = {
            "action": "hypothesis",
            "target_excerpt": "a[i]=-a[i];",
            "claim": "Test whether replacing unary negation by zero minus x is exact",
            "kind": "scalar",
            "dtype": "float",
            "original": "-x",
            "proposed": "0.0f - x",
        }
        return (
            "CURRENT CALIBRATION STEP: execute this unrelated format exercise. "
            "Use scalar variable x, NOT a[i]. Do not replace the proposed expression "
            "by the original identity. Return one JSON action shaped as: "
            + json.dumps(sample)
        )
    if "SIMD experiment with explicit replay" in missing:
        negative = next(
            r
            for r in results
            if r["action"] == "hypothesis"
            and r["result"].get("status") == "counterexample"
            and r["request"].get("kind") == "scalar"
        )
        bits = negative["result"]["reports"][0]["counterexample"]["inputs"][0]["x"][0]
        return (
            "CURRENT CALIBRATION STEP: test a SIMD fragment of your choice. "
            "Both original/proposed MUST be complete bodies declaring local vectors "
            "from x/y/z and writing out. A bare expression with undefined v is invalid. "
            "For a syntax-only exercise vector identity is allowed here. Each body "
            'may be "__m256 v = _mm256_loadu_ps(x); _mm256_storeu_ps(out,v);". '
            "Use kind simd,dtype float,target_excerpt a[i]=-a[i]; and inputs exactly "
            + json.dumps([{"x": [bits] * 8}])
            + ". Explain this is not a proof of negation."
        )
    return (
        "CURRENT CALIBRATION STEP: submit the complete calibration_negate function. "
        "Reject the disproven zero-minus-x idea. You MAY return the unchanged SOURCE "
        "for this functional task; no acceleration is required. Choose your code. "
        "Reference the scalar experiment turn in evidence and explain in revision "
        "which instruction is unavailable, the signed-zero counterexample, and how "
        "you rejected/corrected the idea. Do not return another hypothesis now."
    )


def native(output, *, baseline, timeout):
    relative = output.relative_to(ROOT).as_posix()
    container = "isac-early-calibration-" + identity(str(output))[:16]
    args = [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "--pull",
        "never",
        "-T",
        "--name",
        container,
    ]
    for name in ("Backend", "eval", "work"):
        args += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
    args += [
        "-v",
        f"{output.as_posix()}:/app/{relative}:rw",
        "-e",
        "PYTHONPATH=/app",
        "-e",
        "LLM_ENABLED=0",
        "--entrypoint",
        "python",
        "benchmark-runner",
        "-B",
        "-m",
        "eval.tsvc151.early_calibration_native",
        "--output",
        "/app/" + relative,
    ]
    if baseline:
        args.append("--baseline")
    try:
        with (output / ("baseline.log" if baseline else "native.log")).open("w") as log:
            subprocess.run(
                args,
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=True,
            )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=15, check=False
        )
        raise
    return agent.old.read(
        output / ("baseline-result.json" if baseline else "native-result.json")
    )


def prepare(output):
    return agent.prepare(
        output,
        "calibration_negate",
        "C",
        seed=20261111,
        calls=12,
        experiments=8,
        candidates=4,
        calibration={"source": SOURCE, "instructions": INSTRUCTIONS},
    )


def assess(output):
    output = Path(output).resolve()
    rows = agent.old.read(output / "results.json")
    calls = agent.old.read(output / "protocol.json")
    state = agent.old.read(output / "state.json")
    agent.old.terminal_receipt(output, verify=True)
    # Read-only: missing history must not be recreated by assessment.
    dbpath = output / "calls.sqlite3"
    with sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True) as db:
        requests = [
            {"stage": stage, "status": status, "request": json.loads(payload)}
            for stage, status, payload in db.execute(
                "SELECT stage,status,request FROM calls ORDER BY stage"
            )
        ]
    negative = [
        r
        for r in rows
        if r["action"] == "hypothesis" and r["result"].get("status") == "counterexample"
    ]

    def was_delivered(row):
        for req in requests:
            if req["status"] != "success" or req["stage"] <= f"turn-{row['turn']:03d}":
                continue
            for message in req["request"]["messages"]:
                if message.get("role") != "user":
                    continue
                try:
                    feedback = json.loads(message["content"])
                except (ValueError, TypeError):
                    continue
                if feedback.get("turn") == row["turn"] and feedback.get(
                    "result"
                ) == agent.bounded_feedback(row["result"]):
                    return True
        return False

    delivered = bool(negative) and all(was_delivered(r) for r in negative)
    lookup = any(
        r["action"] == "lookup"
        and r["request"].get("name") == "_mm256_mask_add_ps"
        and r["result"].get("availability") == "unavailable"
        for r in rows
        if r["request"]
    )
    scalar_rows = [
        r for r in negative if r["request"] and r["request"].get("kind") == "scalar"
    ]
    scalar = bool(scalar_rows)
    replay_bits = {
        report["counterexample"]["inputs"][0]["x"][0].lower().removeprefix("0x")
        for r in scalar_rows
        for report in r["result"].get("reports", [])
        if report.get("counterexample")
    }
    simd = any(
        r["action"] == "hypothesis"
        and r["request"].get("kind") == "simd"
        and r["result"].get("status") in {"counterexample", "no_counterexample"}
        and r["result"].get("explicit_input_count", 0) > 0
        and all(report.get("explicit_results") for report in r["result"].get("reports", []))
        and any(
            len(inp["x"]) == (8 if r["request"]["dtype"] == "float" else 4)
            and all(v.lower().removeprefix("0x") in replay_bits for v in inp["x"])
            for inp in r["request"].get("inputs", [])
        )
        for r in rows
        if r["request"]
    )
    corrected = [
        r
        for r in rows
        if r["action"] == "candidate" and r["result"].get("validation_passed")
    ]
    scalar_turns = {r["turn"] for r in scalar_rows}
    linked = any(
        any(
            link["turn"] in scalar_turns
            and link["turn"] < r["turn"]
            and link["status"] == "counterexample"
            for link in r.get("experiment_links", [])
        )
        for r in corrected
    )
    checks = {
        "lookup": lookup,
        "scalar_counterexample": scalar,
        "counterexample_delivered": delivered,
        "simd_specific_input": simd,
        "correct_full_candidate": bool(corrected),
        "counterexample_link": linked,
    }
    report = {
        "passed": state["status"] == "finished" and all(checks.values()),
        "ready_for_main": False,
        "checks": checks,
        "source_sha256": calls["source_sha256"],
        "protocol_sha256": identity(calls),
        "calibration_only": True,
        "semantic_revision_review": "required before main study freeze",
        "helpers": agent.hashes(),
        "implementation": agent.implementation_hash(),
        "artifacts": {
            p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in output.rglob("*")
            if p.is_file()
            and p.name
            not in {
                "assessment.json",
                "semantic-review.json",
                "controller.log",
                "controller-error.log",
                "process-id.txt",
                "writer.lock",
            }
        },
    }
    write_json(output / "assessment.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--assess", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        agent.run(args.output)
    if args.assess:
        print(json.dumps(assess(args.output)), flush=True)
