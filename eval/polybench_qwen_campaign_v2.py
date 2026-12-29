"""Separate three-case compact-context repair calibration; old runs stay frozen."""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.tsvc_context import ROOT
from eval import polybench_repair_context as repair_context
from eval.polybench_matrix_trial import CASES, discover
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.source_patch_tools import file_sha, identity, read
from eval.tsvc151.trace_reference_repair import request

SYSTEM = """Optimize the marked PolyBench C99 kernel for GCC and Clang -O3 -mavx2.
Return exactly JSON {"replacement":"complete replacement region", "reason":"brief"}.
Replace ONLY the text between #pragma scop and #pragma endscop, not the markers.
The original source remains the reference, including on repair attempts. Preserve
all arrays, intermediate state and outputs for every allowed size, not just supplied
initialization. Preserve float32 arithmetic and each dependent accumulation order,
signed zeros, NaN class and infinity signs. No fast-math, FMA, reassociation, new
restrict/alias assumptions, fixed outputs, skipping required work, helper/main edits,
I/O, assembly or system calls. Existing main allocations are disjoint. All MINI,
SMALL, MEDIUM, LARGE sizes must remain valid. Existing declarations remain visible;
you may introduce local C99 temporaries. No directives except #pragma omp simd.
Try a useful faster schedule or implementation. After failure minimally repair the
previous replacement using actual feedback; do not silently change the reference.
Every answer spends one model call, including malformed or truncated answers.
"""


def boundaries(source):
    if source.count("#pragma scop") != 1 or source.count("#pragma endscop") != 1:
        raise ValueError("Require one exact marked kernel")
    start = source.index("#pragma scop") + len("#pragma scop")
    end = source.index("#pragma endscop")
    if start >= end:
        raise ValueError("Invalid source boundaries")
    return start, end


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def materialize(source, reply):
    choices = reply.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("Require one model choice")
    choice = choices[0]
    message = choice.get("message", {})
    if choice.get("finish_reason") != "stop" or message.get("refusal"):
        raise ValueError("Incomplete or refused response; call is spent")
    value = json.loads(message.get("content", ""), object_pairs_hook=_object)
    if not isinstance(value, dict) or set(value) != {"replacement", "reason"}:
        raise ValueError("Require exactly replacement and reason")
    replacement, reason = value["replacement"], value["reason"]
    if (
        not isinstance(replacement, str)
        or not 1 <= len(replacement) <= 24000
        or not isinstance(reason, str)
        or not 1 <= len(reason) <= 1600
    ):
        raise ValueError("Invalid replacement/reason bounds")
    if any(s in replacement for s in ("\\", "%:", "??=", "\x00")):
        raise ValueError("Escapes/directive digraphs forbidden")
    for line in replacement.splitlines():
        if "#" in line and not re.fullmatch(r"\s*#pragma omp simd\s*", line):
            raise ValueError("Only plain omp simd directives allowed")
    code = re.sub(r"/\*.*?\*/|//[^\n]*", " ", replacement, flags=re.S)
    if re.search(r"\b(?:return|goto|asm|__asm__|volatile|restrict|__restrict__)\b", code):
        raise ValueError("Forbidden control, assembly or stronger memory assumptions")
    code = re.sub(r"(?m)^\s*#pragma omp simd\s*$", "", code)
    if any(
        name not in {"for", "if", "while", "sizeof", "SCALAR_VAL"}
        for name in re.findall(r"\b([A-Za-z_]\w*)\s*\(", code)
    ):
        raise ValueError("New function calls are not supported in this protocol")
    start, end = boundaries(source)
    candidate = source[:start] + "\n" + replacement + "\n" + source[end:]
    return candidate, value


def messages(source, header, previous, feedback, remaining, best_correct=None):
    return repair_context.messages(
        source,
        header,
        previous,
        feedback,
        remaining,
        system=SYSTEM,
        best_correct=best_correct,
    )


def unchanged_region(source, replacement):
    start, end = boundaries(source)

    def tokens(code):
        code = re.sub(r"/\*.*?\*/|//[^\n]*", " ", code, flags=re.S)
        return re.findall(r"\w+|[^\s]", code)

    return tokens(source[start:end]) == tokens(replacement)


def correct_rank(native):
    ratios = [
        t["speedup"]
        for c in native.get("feedback", {}).get("compilers", [])
        for t in c.get("timings", [])
        if isinstance(t.get("speedup"), (int, float))
    ]
    return (
        native.get("speed_confirmed") is True and native.get("useful_simd_present") is True,
        min(ratios, default=0.0),
    )


def native_check(case, candidate, output, deadline):
    relative = output.resolve().relative_to(ROOT.resolve()).as_posix()
    parent = output.parent.resolve()
    container = "isac-polybench-qwen-" + identity(str(output))[:16]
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
    for name in ("Backend", "eval", "examples"):
        args += ["-v", f"{ROOT.as_posix()}/{name}:/app/{name}:ro"]
    parent_relative = parent.relative_to(ROOT.resolve()).as_posix()
    args += [
        "-v",
        f"{parent.as_posix()}:/app/{parent_relative}:rw",
        "-e",
        "PYTHONPATH=/app",
        "-e",
        "LLM_ENABLED=0",
        "--entrypoint",
        "python",
        "benchmark-runner",
        "-u",
        "-B",
        "-m",
        "eval.polybench_qwen_native",
        "--root",
        "/app/examples/polybench",
        "--case",
        case,
        "--candidate",
        "/app/" + candidate.resolve().relative_to(ROOT).as_posix(),
        "--output",
        "/app/" + relative,
    ]
    try:
        with (parent / "native-dispatch.log").open("w", encoding="utf-8") as stream:
            subprocess.run(
                args,
                cwd=ROOT,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=max(1, min(300, deadline - time.time())),
                check=True,
            )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=15, check=False
        )
        raise
    return read(output / "result.json")


def run_case(case, folder, corpus, model_protocol):
    if folder.exists():
        raise ValueError("Existing case dispatch is never repeated automatically")
    path = discover(corpus, case)
    source, header = path.read_text(encoding="utf-8"), path.with_suffix(".h").read_text()
    boundaries(source)
    protocol = {
        "case": "polybench:" + case,
        "model": model_protocol["model"],
        "model_path": model_protocol["model_path"],
        "context_tokens": 24576,
        "tokens": 48000,
        "calls": 6,
        "full_checks": 4,
        "seconds": 900,
        "parameters": {**copy.deepcopy(model_protocol["parameters"]), "max_tokens": 2048},
        "source_sha256": digest(source),
        "source_file_sha256": file_sha(path),
        "header_sha256": file_sha(path.with_suffix(".h")),
        "code_hashes": {
            name: file_sha(Path(__file__).with_name(name))
            for name in (
                "polybench_qwen_campaign_v2.py",
                "polybench_repair_context.py",
                "polybench_qwen_native.py",
                "polybench_matrix_trial.py",
            )
        },
        "no_previous_solutions_or_measurements_supplied": True,
        "numeric_contract": "Exact float32, signed zero, NaN class, no FMA/fast-math",
        "selection_policy": "v2.1: confirmed SIMD gain, then minimum observed speedup",
    }
    historical = ROOT / "work/polybench-qwen-20261113" / case / "result.json"
    if historical.is_file():
        history = read(historical)
        protocol["previous_experiment_cost"] = {
            key: history.get(key) for key in ("model_calls", "tokens_known", "full_checks")
        }
    folder.mkdir(parents=True)
    write_json(folder / "protocol.json", protocol)
    (folder / "source.c").write_text(source, encoding="utf-8")
    snapshot = folder / "implementation"
    snapshot.mkdir()
    for name in protocol["code_hashes"]:
        shutil.copyfile(Path(__file__).with_name(name), snapshot / name)
    ledger = CallLedger(
        folder / "polybench-calls.sqlite3", binding=identity(protocol), limit=6
    )
    deadline, started = time.time() + 900, time.monotonic()
    previous, feedback, used_tokens, checks, invalid = None, None, 0, 0, 0
    row = {"case": case, "status": "budget_exhausted", "attempts": []}
    best_correct = None
    seen = {
        repair_context.fingerprint(source[boundaries(source)[0] : boundaries(source)[1]]): {
            "turn": "reference",
            "feedback": {},
        }
    }
    try:
        for turn in range(6):
            if checks >= 4 or time.time() >= deadline:
                break
            if {
                name: file_sha(Path(__file__).with_name(name))
                for name in protocol["code_hashes"]
            } != protocol["code_hashes"]:
                raise RuntimeError("Frozen campaign implementation changed")
            prompt = messages(
                source,
                header,
                previous,
                feedback,
                {
                    "model_calls": 6 - len(ledger.rows()),
                    "full_checks": 4 - checks,
                    "tokens": 48000 - used_tokens,
                    "seconds": max(0, int(deadline - time.time())),
                },
                best_correct,
            )
            attempt = folder / f"attempt-{turn}"
            attempt.mkdir()
            write_json(attempt / "messages.json", {"messages": prompt})
            reply = request(
                prompt, protocol, ledger, f"generate-{turn}", used_tokens, deadline
            )
            write_json(attempt / "reply.json", reply)
            cost = reply.get("usage", {}).get("total_tokens")
            if type(cost) is not int or cost < 0:
                raise RuntimeError("Unknown token cost; stop without retry")
            used_tokens += cost
            try:
                candidate, action = materialize(source, reply)
            except (ValueError, TypeError, KeyError) as exc:
                invalid += 1
                feedback = {"stage": "model_request_rejected", "error": str(exc)}
                row["attempts"].append({"turn": turn, **feedback})
                write_json(attempt / "rejection.json", feedback)
                continue
            previous = action["replacement"]
            key = repair_context.fingerprint(previous)
            if key in seen:
                feedback = {
                    **seen[key]["feedback"],
                    "stage": "duplicate_replacement",
                    "already_seen": seen[key]["turn"],
                    "error": "No native work: token-equivalent code already supplied",
                }
                row["attempts"].append({"turn": turn, **feedback})
                write_json(attempt / "duplicate.json", feedback)
                continue
            seen[key] = {"turn": turn, "feedback": {}}
            candidate_path = attempt / "candidate.c"
            candidate_path.write_text(candidate, encoding="utf-8")
            checks += 1
            write_json(
                attempt / "native-reserved.json",
                {"candidate_sha256": file_sha(candidate_path), "full_check": checks},
            )
            native_started = time.monotonic()
            native = native_check(case, candidate_path, attempt / "native", deadline)
            feedback = native.get("feedback", native)
            seen[key]["feedback"] = feedback
            row["attempts"].append(
                {
                    "turn": turn,
                    "candidate_sha256": file_sha(candidate_path),
                    "native": native,
                    "native_seconds": time.monotonic() - native_started,
                }
            )
            write_json(folder / "progress.json", row)
            if native.get("correctness_passed") is True:
                status = (
                    "verified_gain_pending_manual_review"
                    if native.get("speed_confirmed") is True
                    and native.get("useful_simd_present") is True
                    else "correct_candidate_no_confirmed_simd_gain"
                )
                tested_correct = {
                    "candidate_id": repair_context.candidate_id(source, previous),
                    "turn": turn,
                    "candidate_sha256": file_sha(candidate_path),
                    "native_result_reference": str(attempt / "native/result.json"),
                    "selection_rank": correct_rank(native),
                }
                if best_correct is None or correct_rank(native) > tuple(
                    best_correct["selection_rank"]
                ):
                    best_correct = tested_correct
                row["best_correct_candidate"] = best_correct
                row.update(status=status, selected_turn=turn)
                if status == "verified_gain_pending_manual_review":
                    break
                feedback = {
                    **feedback,
                    "next_task": "Correct, gain unconfirmed; try another transformation",
                }
    except Exception as exc:
        row.update(
            status="stand_error_or_uncertain_dispatch", error=f"{type(exc).__name__}: {exc}"
        )
    finally:
        if best_correct is not None and row.get("status") not in {
            "verified_gain_pending_manual_review",
            "stand_error_or_uncertain_dispatch",
        }:
            row.update(
                status="best_correct_no_confirmed_simd_gain",
                selected_turn=best_correct["turn"],
            )
        calls = ledger.rows()
        row.update(
            model_calls=len(calls),
            tokens_known=used_tokens,
            full_checks=checks,
            invalid_responses=invalid,
            wall_seconds=time.monotonic() - started,
            model_seconds=sum(c.get("seconds") or 0 for c in calls),
            unknown_calls=sum(c["status"] != "success" for c in calls),
        )
        write_json(folder / "result.json", row)
    return row


def run_campaign(output, corpus, cases=("2mm", "3mm", "gemm")):
    output, corpus = output.resolve(), corpus.resolve()
    output.relative_to(ROOT.resolve())
    if output.exists():
        raise ValueError("Use a fresh campaign directory; no silent resume")
    if any(case not in CASES for case in cases):
        raise ValueError("Unknown PolyBench case")
    model = read(ROOT / "work/matrix-continuation-20261113/model/s256/protocol.json")
    output.mkdir(parents=True)
    write_json(
        output / "protocol.json",
        {
            "cases": list(cases),
            "model": model["model"],
            "context_tokens": 24576,
            "max_calls_per_case": 6,
            "max_checks_per_case": 4,
            "previous_solutions_supplied": False,
            "variant": "compact-candidate-bound-repair-v2.1",
            "case_ledger": "polybench-calls.sqlite3",
        },
    )
    rows = []
    for case in cases:
        print(case, "started", flush=True)
        try:
            row = run_case(case, output / case, corpus, model)
        except Exception as exc:
            row = {
                "case": case,
                "status": "preflight_error",
                "error": str(exc),
                "model_calls": 0,
                "full_checks": 0,
            }
        rows.append(row)
        write_json(output / "summary.json", {"cases": rows, "denominator": len(cases)})
        print(case, row["status"], flush=True)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT / "examples/polybench")
    parser.add_argument("--case", action="append", choices=CASES)
    args = parser.parse_args()
    run_campaign(
        args.output, args.root, tuple(args.case) if args.case else ("2mm", "3mm", "gemm")
    )
