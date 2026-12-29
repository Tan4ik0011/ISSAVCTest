"""Standalone, budgeted Qwen experiment agent; never executes C++ on the host."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151.checked_plan import MODEL, MODEL_PATH, http_json, identity
from eval.tsvc151.model_call_ledger import CallLedger

COHORT = [
    "s271",
    "s2711",
    "s2712",
    "vif",
    "s273",
    "s274",
    "s278",
    "s279",
    "s253",
    "s443",
    "s1113",
    "s116",
    "s211",
    "s212",
    "s1213",
    "s241",
    "s242",
    "s2251",
    "s114",
    "s115",
    "s2233",
    "s235",
    "s314",
    "s315",
    "s3111",
    "s352",
    "s353",
    "s4113",
    "s251",
    "s3251",
]
API = "http://127.0.0.1:8081"
SYSTEM = """Optimize the supplied C++17 TSVC2 function for single-thread AVX2.
Preserve every observable effect, exact floating point order, signed zeros,
NaN/Inf behavior, aliases, bounds and dependent iterations. No fast-math,
FMA, new restrict/alignment assumptions, helpers, macros, pragmas, allocations,
IO, threads or inline assembly. Return only one JSON action per turn.
Actions: {"action":"candidate","code":"complete replacement function and includes"},
or {"action":"finish","reason":"..."}.
Allowed includes: immintrin.h,cstdint,cstddef,cstring. Environment is immutable.
Feedback from tests is experimental evidence, never a universal proof.
You choose transformations and whether to repair or stop. No worked answers supplied.
"""
TOOLS = """Additional actions:
{"action":"lookup","name":"_mm256_add_ps"}
{"action":"hypothesis","original":"x","proposed":"x + 0.0f","dtype":"float"}
Hypotheses use scalar expressions in x,y with dtype float or double.
Lookup and hypothesis actions consume the same model budget as candidate actions.
"""


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


@contextmanager
def lock(output):
    import os

    with (output / "writer.lock").open("a+b") as stream:
        stream.write(b"0")
        stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def hashes():
    paths = [
        Path(__file__),
        ROOT / "eval/tsvc151/model_call_ledger.py",
        ROOT / "Backend/experiment_tools.py",
        ROOT / "Backend/experiment_context.py",
        ROOT / "eval/tsvc151/experiment_native.py",
        ROOT / "eval/tsvc151/experiment_baseline.py",
        ROOT / "work/qwen9b-tsvc2-30-20261110/native_case.py",
        ROOT / "work/qwen9b-tsvc2-30-20261110/batch.py",
        ROOT / "work/proof-before-code-20261110/verify_candidate.py",
        ROOT / "work/october-replay-20261110/replay.py",
        ROOT / "work/tsvc151-20261011/public_special_gate.py",
        ROOT / "eval/tsvc151/baseline.py",
    ]
    return {
        p.relative_to(ROOT).as_posix(): digest(p.read_text(encoding="utf-8")) for p in paths
    }


def prepare(
    output, case, mode, *, calls=6, experiments=3, candidates=2, seconds=1800, tokens=60000
):
    if mode not in {"A", "B", "C"} or calls < 1 or min(experiments, candidates) < 0:
        raise ValueError("Invalid mode or budget")
    if seconds < 1 or tokens < 1:
        raise ValueError("Invalid time/token budget")
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT) or (output / "protocol.json").exists():
        raise ValueError("Use a new output directory inside the workspace")
    row = next(r for r in catalog()["cases"] if r["id"] == case)
    source = (ROOT / row["source"]).read_text(encoding="utf-8")
    if digest(source) != row["source_sha256"]:
        raise ValueError("Pinned source differs")
    output.mkdir(parents=True, exist_ok=True)
    (output / "source.cpp").write_bytes(source.encode())
    protocol = {
        "version": 1,
        "case": case,
        "mode": mode,
        "source_sha256": digest(source),
        "implementation": implementation_hash(),
        "helpers": hashes(),
        "model": MODEL,
        "model_path": MODEL_PATH,
        "calls": calls,
        "experiments": experiments,
        "candidates": candidates,
        "seconds": seconds,
        "tokens": tokens,
        "parameters": {
            "temperature": 0.6,
            "top_p": 0.95,
            "top_k": 20,
            "min_p": 0.0,
            "repeat_penalty": 1.0,
            "seed": 20261110,
            "max_tokens": 6144,
            "stream": False,
        },
    }
    write_json(output / "protocol.json", protocol)
    for name in ("calls", "tools"):
        CallLedger(output / (name + ".sqlite3"), binding=identity(protocol), limit=calls)
    write_json(output / "state.json", {"status": "prepared"})
    return protocol


def parse_action(content, mode):
    action = json.loads(content)
    allowed = {"candidate": {"action", "code"}, "finish": {"action", "reason"}}
    if mode == "C":
        allowed.update(
            lookup={"action", "name"},
            hypothesis={"action", "original", "proposed", "dtype"},
        )
    if (
        not isinstance(action, dict)
        or action.get("action") not in allowed
        or set(action) != allowed[action["action"]]
        or any(not isinstance(v, str) for v in action.values())
    ):
        raise ValueError("Invalid action schema or unavailable action")
    if len(content) > 100000:
        raise ValueError("Action too large")
    return action


def native(output, baseline=False, timeout=1200):
    relative = output.relative_to(ROOT).as_posix()
    container = "isac-agent-" + identity(str(output))[:20]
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
    module = (
        "eval.tsvc151.experiment_baseline"
        if baseline
        else "work.qwen9b-tsvc2-30-20261110.native_case"
    )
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
        module,
        "--output",
        "/app/" + relative,
    ]
    try:
        with (output / ("baseline.log" if baseline else "native.log")).open(
            "a", encoding="utf-8"
        ) as stream:
            subprocess.run(
                args,
                cwd=ROOT,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=True,
            )
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["docker", "rm", "-f", container], capture_output=True, timeout=15, check=False
        )
        raise
    return read(output / ("baseline-result.json" if baseline else "native-result.json"))


def check_candidate(output, source, action, reply, protocol, timeout=1200):
    output.mkdir(parents=True, exist_ok=True)
    (output / "source.cpp").write_bytes(source.encode())
    raw = {
        "raw_response": action["code"],
        "usage": reply.get("usage", {}),
        "finish_reason": "stop",
        "reasoning_content": None,
    }
    write_json(output / "model-code-reply.json", raw)
    write_json(
        output / "generation.json",
        {
            "source_sha256": digest(source),
            "implementation_sha256": protocol["implementation"],
            "raw_reply_sha256": digest(action["code"]),
            "model_reply_sha256": identity(raw),
            "mode": "strict",
            "protocol_sha256": identity(protocol),
        },
    )
    return native(output, timeout=timeout)


def dispatch(output, action, reply, protocol, source, timeout=1200):
    from Backend.experiment_tools import ExperimentTools

    kind = action["action"]
    if kind == "candidate":
        return check_candidate(output, source, action, reply, protocol, timeout)
    if kind == "finish":
        return {"status": "model_finished", "reason": action["reason"]}
    tool = ExperimentTools(output, timeout=min(120, timeout))
    if kind == "lookup":
        return tool.lookup(action["name"])
    return tool.hypothesis({k: v for k, v in action.items() if k != "action"})


def model_reply(messages, protocol, ledger, stage, remaining, used_tokens):
    payload = {"model": MODEL, "messages": messages, **protocol["parameters"]}
    saved = ledger.success(stage, payload)
    if saved is not None:
        return saved
    rendered = http_json(
        API + "/apply-template", {"messages": messages, "add_generation_prompt": True}
    )["prompt"]
    tokenized = http_json(API + "/tokenize", {"content": rendered, "add_special": False})
    estimate = len(tokenized["tokens"]) + payload["max_tokens"]
    if estimate > 16384 or used_tokens + estimate > protocol["tokens"]:
        raise ValueError("Context or total token budget exhausted before dispatch")
    props = http_json(API + "/props")
    if props.get("model_alias") != MODEL or props.get("model_path") != MODEL_PATH:
        raise RuntimeError("Wrong active model")
    if props.get("default_generation_settings", {}).get("n_ctx") != 16384:
        raise RuntimeError("Wrong model context size")
    if any(s.get("is_processing") for s in http_json(API + "/slots")):
        raise RuntimeError("Model occupied")
    call = ledger.reserve(stage, payload)
    started = time.monotonic()
    try:
        reply = http_json(API + "/v1/chat/completions", payload, timeout=max(1, remaining))
    except Exception as error:
        ledger.finish(
            call, status="uncertain", error=str(error), seconds=time.monotonic() - started
        )
        raise RuntimeError("Uncertain call reserved; automatic retry forbidden") from error
    ledger.finish(
        call, status="success", response=reply, seconds=time.monotonic() - started
    )
    return reply


def run(output):
    from Backend.experiment_context import build_brief

    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Output outside workspace")
    with lock(output):
        protocol = read(output / "protocol.json")
        source = (output / "source.cpp").read_text(encoding="utf-8")
        if (
            protocol["helpers"] != hashes()
            or protocol["implementation"] != implementation_hash()
            or protocol["source_sha256"] != digest(source)
        ):
            raise ValueError("Frozen code or source changed")
        state = read(output / "state.json")
        if state["status"] == "finished":
            terminal_receipt(output, verify=True)
            return state
        if any(not (output / (n + ".sqlite3")).is_file() for n in ("calls", "tools")):
            raise RuntimeError("Dispatch history missing; refusing to reset budget")
        if (output / "STOP").exists():
            raise RuntimeError("STOP file present")
        state.setdefault("started_at", time.time())
        state.update(status="running")
        write_json(output / "state.json", state)
        ledger = CallLedger(
            output / "calls.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        tools = CallLedger(
            output / "tools.sqlite3", binding=identity(protocol), limit=protocol["calls"]
        )
        try:
            baseline_path = output / "baseline-result.json"
            if baseline_path.exists():
                baseline = read(baseline_path)
            else:
                # Reserve before executing: an interrupted baseline is not replayed.
                marker = output / "baseline-reserved.json"
                if marker.exists():
                    raise RuntimeError("Partial baseline; inspect before retry")
                remaining = protocol["seconds"] - (time.time() - state["started_at"])
                if remaining <= 0:
                    raise RuntimeError("Time budget exhausted before baseline")
                write_json(marker, {"reserved_at": time.time()})
                baseline = native(output, baseline=True, timeout=min(1200, remaining))
            if not baseline["passed"]:
                raise RuntimeError("Source/source baseline failed")
            native_report = output / "baseline/cases" / (protocol["case"] + ".json")
            report = read(native_report) if native_report.exists() else baseline
            timing = read(output / "source-measurement.json")
            brief = build_brief(source, baseline=timing, compiler_reports=report)
            write_json(output / "brief.json", brief)
            task = brief["base"].copy()
            task["budget"] = {
                key: protocol[key]
                for key in ("calls", "experiments", "candidates", "seconds", "tokens")
            }
            if protocol["mode"] != "A":
                task["facts"] = brief["facts"]
            messages = [
                {
                    "role": "system",
                    "content": SYSTEM + (TOOLS if protocol["mode"] == "C" else ""),
                },
                {"role": "user", "content": json.dumps(task)},
            ]
            used_tokens = experiments = candidates = 0
            results = []
            for turn in range(protocol["calls"]):
                remaining = protocol["seconds"] - (time.time() - state["started_at"])
                stage = f"turn-{turn:03d}"
                already_dispatched = any(row["stage"] == stage for row in ledger.rows())
                if (
                    remaining <= 0 or (output / "STOP").exists()
                ) and not already_dispatched:
                    state["stop_reason"] = "time_or_stop_limit"
                    break
                state.update(turn=turn, phase="model", tokens=used_tokens)
                write_json(output / "state.json", state)
                reply = model_reply(
                    messages, protocol, ledger, stage, remaining, used_tokens
                )
                usage = reply.get("usage", {})
                if type(usage.get("total_tokens")) is not int or usage["total_tokens"] < 0:
                    raise RuntimeError("Missing token usage; stop rather than undercount")
                used_tokens += usage["total_tokens"]
                choice = reply["choices"][0]
                text = choice["message"].get("content") or ""
                messages.append({"role": "assistant", "content": text})
                try:
                    if choice["finish_reason"] != "stop":
                        raise ValueError("Truncated output")
                    action = parse_action(text, protocol["mode"])
                    kind = action["action"]
                    if kind in {"lookup", "hypothesis"}:
                        if experiments >= protocol["experiments"]:
                            raise ValueError("Experiment/reference budget exhausted")
                        experiments += 1
                    if kind == "candidate":
                        if candidates >= protocol["candidates"]:
                            raise ValueError("Candidate budget exhausted")
                        candidates += 1
                except (ValueError, TypeError) as error:
                    result = {"status": "invalid_action", "error": str(error)}
                    kind = "invalid"
                else:
                    request = {"action": action, "reply_sha256": identity(reply)}
                    result = tools.success(stage, request)
                    if result is None:
                        remaining = protocol["seconds"] - (
                            time.time() - state["started_at"]
                        )
                        allowance = 1200 if kind == "candidate" else 120
                        if remaining < 20 and kind != "finish":
                            result = {"status": "insufficient_time_for_action"}
                        else:
                            ticket = tools.reserve(stage, request)
                            try:
                                result = dispatch(
                                    output / stage,
                                    action,
                                    reply,
                                    protocol,
                                    source,
                                    timeout=min(allowance, remaining),
                                )
                            except ValueError as error:
                                result = {
                                    "status": "invalid_tool_request",
                                    "error": str(error),
                                }
                            tools.finish(ticket, status="success", response=result)
                results.append({"turn": turn, "action": kind, "result": result})
                write_json(output / "results.json", results)
                feedback = {
                    "result": result,
                    "remaining": {
                        "model_calls": protocol["calls"] - turn - 1,
                        "experiments": protocol["experiments"] - experiments,
                        "candidates": protocol["candidates"] - candidates,
                        "tokens": protocol["tokens"] - used_tokens,
                    },
                }
                messages.append({"role": "user", "content": json.dumps(feedback)[:16000]})
                if result.get("accepted") or kind == "finish":
                    break
            state.update(
                status="finished",
                tokens=used_tokens,
                model_calls=len(ledger.rows()),
                experiments=experiments,
                candidates=candidates,
                seconds=time.time() - state["started_at"],
            )
        except Exception as error:
            state.update(status="needs_attention", error=str(error))
            write_json(output / "state.json", state)
            raise
        write_json(output / "state.json", state)
        terminal_receipt(output)
        return state


def terminal_receipt(output, *, verify=False):
    path = output / "terminal.json"
    if verify:
        receipt = read(path)
        for name, expected in receipt.items():
            file = (output / name).resolve()
            if (
                not file.is_relative_to(output)
                or not file.is_file()
                or hashlib.sha256(file.read_bytes()).hexdigest() != expected
            ):
                raise ValueError("Terminal evidence missing or changed: " + name)
    else:
        write_json(
            path,
            {
                p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(output.rglob("*"))
                if p.is_file()
                and p.name
                not in {
                    "writer.lock",
                    "terminal.json",
                    "controller.log",
                    "controller-error.log",
                    "process-id.txt",
                }
            },
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--case", default="s271", choices=COHORT)
    parser.add_argument("--mode", default="C", choices=["A", "B", "C"])
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--calls", type=int, default=6)
    parser.add_argument("--seconds", type=int, default=1800)
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output, args.case, args.mode, calls=args.calls, seconds=args.seconds)
    if args.run:
        print(json.dumps(run(args.output)), flush=True)


if __name__ == "__main__":
    main()
