"""Opt-in, two-call semantic-plan experiment. Native work is runner-only.

This does not alter existing sessions, budgets or UI strategies. The dedicated
ledger counts every plan/code HTTP request, including interrupted requests.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import HEADERS, apply_response, digest, function_contract
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT, catalog
from eval.tsvc151.model_call_ledger import CallLedger

MODEL = "qwen3.5-9b"
MODEL_PATH = (
    "/root/.cache/huggingface/hub/models--unsloth--Qwen3.5-9B-GGUF/"
    "snapshots/3885219b6810b007914f3a7950a8d1b469d598a5/"
    "Qwen3.5-9B-Q4_K_M.gguf"
)
AUDIT_FILES = (
    "eval/tsvc151/checked_plan.py", "eval/tsvc151/model_call_ledger.py",
    "eval/tsvc151/baseline.py", "work/october-replay-20261110/replay.py",
    "work/tsvc151-20261011/public_special_gate.py",
    "work/proof-before-code-20261110/verify_candidate.py",
)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def identity(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False))


def save_once(path, value):
    if path.exists():
        if read(path) != value:
            raise ValueError("Existing artifact differs: " + str(path))
    else:
        write_json(path, value)


def _modules():
    from Backend import guarded_effect_ir, semantic_plan

    return guarded_effect_ir, semantic_plan


def prepare(output, case="s271", gate="enforce"):
    if gate not in {"observe", "enforce"}:
        raise ValueError("Unknown gate mode")
    if (output / "protocol.json").exists():
        raise ValueError("Protocol already frozen; use a new output or resume generation")
    row = next((row for row in catalog()["cases"] if row["id"] == case), None)
    if row is None:
        raise ValueError("Unknown pinned TSVC case")
    source = (ROOT / row["source"]).read_text(encoding="utf-8")
    ir, _ = _modules()
    analysis = ir.extract_source(source)
    if analysis["status"] != "supported":
        raise ValueError("Source outside the checked-plan subset: " + analysis["reason"])
    output.mkdir(parents=True, exist_ok=True)
    protocol = {
        "version": "checked-plan-cli-v1", "case": case, "mode": "strict",
        "gate": gate, "model": MODEL, "model_path": MODEL_PATH,
        "source_sha256": digest(source),
        "implementation_sha256": implementation_hash(),
        "helper_sha256": {
            name: digest((ROOT / name).read_text(encoding="utf-8")) for name in AUDIT_FILES
        },
        "source_contract_sha256": analysis["contract_sha256"],
        "source_effect_sha256": identity(analysis),
        "parameters": {
            "temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0,
            "repeat_penalty": 1.0, "seed": 20261110, "max_tokens": 6144,
            "stream": False,
        },
        "context_tokens": 16384, "max_model_calls": 2, "timeout_seconds": 1800,
        "scope": "Pinned disjoint FP32 guarded pointwise subset; not general proof",
    }
    (output / "source.cpp").write_bytes(source.encode())
    save_once(output / "source-effect.json", analysis)
    save_once(output / "protocol.json", protocol)
    CallLedger(output / "calls.sqlite3", binding=identity(protocol), limit=2)
    print(json.dumps({"status": "prepared", "case": case, "gate": gate}), flush=True)


def load_protocol(output):
    protocol = read(output / "protocol.json")
    if protocol["version"] != "checked-plan-cli-v1":
        raise ValueError("Unknown protocol")
    if implementation_hash() != protocol["implementation_sha256"]:
        raise ValueError("Frozen Backend implementation changed")
    for name, sha in protocol["helper_sha256"].items():
        if (name not in AUDIT_FILES
                or digest((ROOT / name).read_text(encoding="utf-8")) != sha):
            raise ValueError("Frozen helper changed: " + name)
    if set(protocol["helper_sha256"]) != set(AUDIT_FILES):
        raise ValueError("Incomplete helper bindings")
    source = (output / "source.cpp").read_text(encoding="utf-8")
    if digest(source) != protocol["source_sha256"]:
        raise ValueError("Frozen source changed")
    if identity(read(output / "source-effect.json")) != protocol["source_effect_sha256"]:
        raise ValueError("Frozen source effects changed")
    if not (output / "calls.sqlite3").is_file():
        raise ValueError("Missing call history; cannot reset the budget on resume")
    ledger = CallLedger(
        output / "calls.sqlite3", binding=identity(protocol),
        limit=protocol["max_model_calls"],
    )
    return protocol, source, ledger


def _url(root):
    if root not in {"http://127.0.0.1:8081", "http://localhost:8081"}:
        raise ValueError("This local experiment requires the local llama API on port 8081")
    return root


def http_json(url, payload=None, timeout=30):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Model response exceeds the limit")
    return json.loads(raw)


def model_request(output, stage, messages, protocol, ledger, api):
    payload = {"model": protocol["model"], "messages": messages, **protocol["parameters"]}
    if stage == "plan":
        _, plans = _modules()
        source = (output / "source.cpp").read_text(encoding="utf-8")
        payload["response_format"] = plans.plan_response_format(source)
    cached = ledger.success(stage, payload)
    if cached is not None:
        result = cached
    else:
        if any(slot.get("is_processing") for slot in http_json(api + "/slots")):
            raise ValueError("Local model is occupied; no request was reserved")
        call_id = ledger.reserve(stage, payload)
        save_once(output / (stage + "-request.json"), payload)
        print(json.dumps({"stage": stage, "call_id": call_id}), flush=True)
        started = time.monotonic()
        try:
            result = http_json(
                api + "/v1/chat/completions", payload,
                timeout=protocol["timeout_seconds"],
            )
            result["experiment_seconds"] = time.monotonic() - started
        except Exception as error:
            ledger.finish(call_id, status="uncertain", error=str(error),
                          seconds=time.monotonic() - started)
            raise
        ledger.finish(call_id, status="success", response=result,
                      seconds=result["experiment_seconds"])
    save_once(output / (stage + "-response.json"), result)
    choice = result["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("Model answer is truncated or incomplete")
    content = choice["message"].get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Model did not return a visible answer")
    return content


def assemble(source, raw):
    code = raw.strip()
    fence = re.fullmatch(r"```(?:cpp|c\+\+)?\s*\n([\s\S]*?)\n```", code)
    if fence:
        code = fence[1]
    headers = []
    lines = code.splitlines()
    while lines:
        if not lines[0].strip():
            lines.pop(0)
            continue
        match = re.fullmatch(r"\s*#\s*include\s*<([^>]+)>\s*", lines[0])
        if not match:
            break
        if match[1] not in HEADERS:
            raise ValueError("Unknown include in model answer")
        headers.append(match[1])
        lines.pop(0)
    function = "\n".join(lines)
    _, fn, _ = function_contract(source)
    if "```" in function or not re.match(r"float\s+" + re.escape(fn.spelling) + r"\s*\(",
                                          function):
        raise ValueError("Expected a single function-only C++ response")
    # Parse/validate candidate independently in the Linux runner with its SDK.
    return apply_response(source, function, headers, validate=False)


def recorded_candidate(protocol, source, ledger):
    """Replay literal model responses; editing a manifest cannot forge provenance."""
    _, plans = _modules()

    def response(stage, messages):
        payload = {"model": protocol["model"], "messages": messages,
                   **protocol["parameters"]}
        if stage == "plan":
            payload["response_format"] = plans.plan_response_format(source)
        result = ledger.success(stage, payload)
        if result is None or result["choices"][0]["finish_reason"] != "stop":
            raise ValueError("Missing complete recorded model response: " + stage)
        return result["choices"][0]["message"]["content"]

    plan = plans.parse_plan(response("plan", plans.build_plan_messages(source)))
    messages = plans.build_code_messages(
        source, plan, require_verified=protocol["gate"] == "enforce"
    )
    return plan, assemble(source, response("code", messages))


def generate(output, api="http://127.0.0.1:8081"):
    api = _url(api)
    protocol, source, ledger = load_protocol(output)
    props = http_json(api + "/props")
    if (props.get("model_alias") != protocol["model"]
            or props.get("model_path") != protocol["model_path"]
            or props["default_generation_settings"]["n_ctx"] != 16384):
        raise ValueError("Wrong model or context")
    save_once(output / "model-props.json", props)
    _, plans = _modules()
    try:
        raw = model_request(output, "plan", plans.build_plan_messages(source),
                            protocol, ledger, api)
        plan = plans.parse_plan(raw)
        result = plans.check_plan(source, plan)
        save_once(output / "plan.json", plan)
        save_once(output / "plan-check.json", result)
        if result["status"] != "verified" and protocol["gate"] == "enforce":
            write_json(output / "progress.json", {
                "status": "plan_not_verified", "plan_check": result,
            })
            return
        messages = plans.build_code_messages(
            source, plan, require_verified=protocol["gate"] == "enforce"
        )
        raw_code = model_request(output, "code", messages, protocol, ledger, api)
        candidate = assemble(source, raw_code)
        path = output / "candidate.cpp"
        if path.exists() and path.read_text(encoding="utf-8") != candidate:
            raise ValueError("Existing candidate differs")
        path.write_bytes(candidate.encode())
        (output / "function-response.txt").write_text(raw_code, encoding="utf-8")
        save_once(output / "manifest.json", {
            "source_sha256": digest(source), "candidate_sha256": digest(candidate),
            "implementation_sha256": protocol["implementation_sha256"],
            "mode": "strict", "origin": "checked_plan_cli_v1",
            "plan_sha256": identity(plan), "model": protocol["model"],
        })
        write_json(output / "progress.json", {"status": "ready_for_code_check"})
    except Exception as error:
        write_json(output / "progress.json", {
            "status": "generation_failed", "type": type(error).__name__,
            "reason": str(error), "requests_spent": len(ledger.rows()),
        })
        raise
    finally:
        write_json(output / "calls.json", ledger.rows())


def verify(output):
    if os.name != "posix":
        raise RuntimeError("Run code checks and native verification in the isolated runner")
    protocol, source, ledger = load_protocol(output)
    ir, plans = _modules()
    plan = read(output / "plan.json")
    plan_check = plans.check_plan(source, plan)
    candidate = (output / "candidate.cpp").read_text(encoding="utf-8")
    manifest = read(output / "manifest.json")
    recorded_plan, recorded_code = recorded_candidate(protocol, source, ledger)
    if recorded_plan != plan or recorded_code != candidate:
        raise ValueError("Saved plan/code no longer match literal model responses")
    if (manifest["candidate_sha256"] != digest(candidate)
            or manifest["plan_sha256"] != identity(plan)):
        raise ValueError("Candidate or plan changed after generation")
    code_check = ir.audit_candidate(source, candidate)
    save_once(output / "code-check.json", code_check)
    summary = {"plan_check": plan_check, "code_check": code_check,
               "native": None, "accepted": False}
    if protocol["gate"] == "enforce" and (
        plan_check["status"] != "verified" or code_check["status"] != "verified"
    ):
        save_once(output / "summary.json", summary)
        print(json.dumps(summary), flush=True)
        return summary
    native = output / "native"
    if native.exists():
        raise ValueError("Native artifacts already exist; audit before a new native run")
    native.mkdir()
    for name, value in (("source.cpp", source), ("candidate.cpp", candidate)):
        (native / name).write_bytes(value.encode())
    write_json(native / "manifest.json", manifest)
    verifier = importlib.import_module("work.proof-before-code-20261110.verify_candidate")
    summary["native"] = verifier.verify(native)
    summary["accepted"] = (
        plan_check["status"] == code_check["status"] == "verified"
        and summary["native"].get("speed", {}).get("status") == "confirmed"
        and summary["native"].get("public_passed") is True
        and summary["native"].get("closed_passed") is True
    )
    save_once(output / "summary.json", summary)
    print(json.dumps({"accepted": summary["accepted"]}), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "generate", "verify"])
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--case", default="s271")
    parser.add_argument("--gate", choices=["observe", "enforce"], default="enforce")
    args = parser.parse_args()
    output = args.output.resolve()
    if args.action == "prepare":
        prepare(output, args.case, args.gate)
    elif args.action == "generate":
        generate(output)
    else:
        verify(output)


if __name__ == "__main__":
    main()
