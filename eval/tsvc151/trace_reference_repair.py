"""Last bounded continuation: direct JSON, installed reference, historical trace."""

from __future__ import annotations

import argparse
import copy
import json
import math
import shutil
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import trace_repair_pilot as base
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_dialogue_v4 import compact_result
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_patch_tools import verify_seal
from eval.tsvc151.source_request import _positive_integer

PARENT = ROOT / "work/value-trace-s124-20261112/run-v3"
REFERENCE = ROOT / "work/value-trace-s124-20261112/instruction-reference.json"
CAPS = {**base.CAPS, "compilation_requests": 14}
VARIANT = "direct-output-and-installed-compiler-reference-v1"
_BASE_HASHES, _BASE_MESSAGES = base.hashes, base.messages
SYSTEM = (
    base.SYSTEM
    + """
This protocol uses direct output and installed compiler-header reference excerpts.
The trace belongs to an EARLIER candidate; runtime_trace_applies_to_current states
whether it describes this exact saved code. Always diagnose initial_failure/current
code before changing it; preserve successful earlier fixes. Historical values are
observations, not a replacement oracle. The SOURCE remains the original function.
Read the supplied instruction signatures and operand descriptions. They contain
general compiler documentation, not a target-function transformation recipe.
No explanation outside JSON; make the next minimal, measured change or finish.
"""
)


def direct_parameters(parent):
    return {
        **copy.deepcopy(parent),
        "max_tokens": 2048,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_object"},
    }


def hashes():
    return {
        **_BASE_HASHES(),
        "eval/tsvc151/trace_reference_repair.py": base.file_sha(__file__),
    }


def compact_trace(value):
    trace = copy.deepcopy(value)
    keep = {
        k: trace[k]
        for k in (
            "input_recipe",
            "compiler",
            "byte_order",
            "representation",
            "fidelity",
            "scope",
        )
        if k in trace
    }
    keep["initial_buffers"] = {
        name: {k: list(buffer.get(k, []))[:1] for k in ("values", "object_bytes_hex")}
        for name, buffer in trace.get("initial_buffers", {}).items()
        if name in {"b", "c", "d", "e"}
    }
    keep["source_conditions"] = trace.get("source_conditions", [])[:1]
    keep["candidate_values"] = []
    for event in trace.get("candidate_values", []):
        selected = {
            k: event[k]
            for k in ("line", "name", "expression", "index", "lane0", "lane_count")
            if k in event
        }
        if "mask" in event.get("name", "").lower() or "cmp" in event.get("expression", ""):
            selected["uint32_hex"] = event.get("uint32_hex", [])
        keep["candidate_values"].append(selected)
    keep["outputs"] = [
        {k: list(v)[:1] if k in {"values", "uint32_hex"} else v for k, v in row.items()}
        for row in trace.get("outputs", [])
    ]
    return keep


def messages(context, current, history, remaining):
    original = _BASE_MESSAGES(context, current, history, remaining)
    packet = json.loads(original[-1]["content"])
    packet.pop("prior_model_assumptions_unverified", None)
    packet.pop("current_claim_is_unverified", None)
    packet.get("current_saved_proposal", {}).pop("claim", None)
    packet["runtime_trace"] = compact_trace(packet.get("runtime_trace") or {})
    if "runtime_trace_origin" in packet:
        packet["runtime_trace_origin"] = {
            "scope": "Cached observations for an earlier saved candidate",
            "applies_to_current": packet["runtime_trace_applies_to_current"],
        }
    original[0]["content"] = SYSTEM
    original[-1]["content"] = json.dumps(
        packet, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return original


def request(messages, protocol, ledger, stage, used_tokens, deadline):
    """Keep template/tokenization and generation kwargs identical; never retry."""
    context = _positive_integer(protocol.get("context_tokens"), "context_tokens")
    total = _positive_integer(protocol.get("tokens"), "tokens")
    parameters = protocol["parameters"]
    output = _positive_integer(parameters.get("max_tokens"), "parameters.max_tokens")
    if type(used_tokens) is not int or used_tokens < 0 or not math.isfinite(deadline):
        raise ValueError("Invalid request resource accounting")
    if "model" in parameters or "messages" in parameters:
        raise ValueError("Generation parameters cannot override model or messages")
    payload = {**parameters, "model": protocol["model"], "messages": messages}
    saved = ledger.success(stage, payload)
    if saved is not None:
        return saved

    def left():
        remaining = deadline - time.time()
        if remaining <= 0:
            raise ValueError("Wall time budget exhausted before dispatch")
        return remaining

    def http(path, data=None):
        return base.old.http_json(base.old.API + path, data, timeout=min(30, left()))

    template = {"messages": messages, "add_generation_prompt": True}
    if "chat_template_kwargs" in parameters:
        template["chat_template_kwargs"] = copy.deepcopy(parameters["chat_template_kwargs"])
    rendered = http("/apply-template", template)["prompt"]
    count = len(http("/tokenize", {"content": rendered, "add_special": False})["tokens"])
    estimate = count + output
    if estimate > context:
        raise ValueError(
            "Context token budget exhausted before dispatch: "
            f"required={estimate}, context={context}"
        )
    if used_tokens + estimate > total:
        raise ValueError(
            f"Total token budget exhausted before dispatch: used={used_tokens}, "
            f"reserved_call={estimate}, total={total}"
        )
    props = http("/props")
    if (
        props.get("model_alias") != protocol["model"]
        or props.get("model_path") != protocol["model_path"]
        or props.get("default_generation_settings", {}).get("n_ctx") != context
    ):
        raise RuntimeError("Wrong model or context for frozen protocol")
    if any(s.get("is_processing") for s in http("/slots")):
        raise RuntimeError("Model occupied")
    seconds = left()
    ticket = ledger.reserve(stage, payload)
    started = time.monotonic()
    try:
        reply = base.old.http_json(
            base.old.API + "/v1/chat/completions", payload, timeout=seconds
        )
    except Exception as error:
        ledger.finish(
            ticket, status="uncertain", error=str(error), seconds=time.monotonic() - started
        )
        raise RuntimeError("Uncertain model call: automatic retry forbidden") from error
    ledger.finish(
        ticket, status="success", response=reply, seconds=time.monotonic() - started
    )
    return reply


def cached_trace(parent, source):
    context = base.read(parent / "context.json")
    initial_id = context["initial_patch_id"]
    original = RepairPatchTools(parent / "repair-tools", source, base.CASE).get_patch(
        initial_id
    )
    matches = []
    for path in (parent / "diagnostic").glob("*/result.json"):
        verify_seal(path.parent)
        result = base.read(path)
        binding = result.get("binding", {})
        if (
            base.trace_usable(result)
            and binding.get("source_sha256") == base.previous.digest(source)
            and binding.get("candidate_sha256") == original["candidate_sha256"]
        ):
            matches.append((path, result))
    if len(matches) != 1:
        raise ValueError(
            "Need exactly one sealed historical diagnostic for its original patch"
        )
    path, result = matches[0]
    if result.get("feedback") != context["runtime_trace"]:
        raise ValueError("Historical diagnostic context changed")
    return path.parent, result, initial_id


def prepare(output):
    configure()
    coordination = ROOT / "work/value-trace-coordination"
    coordination.mkdir(parents=True, exist_ok=True)
    with base.old.lock(coordination):
        return _prepare(output)


def _prepare(output):
    output = Path(output).resolve()
    if output.exists() or not output.is_relative_to(ROOT):
        raise ValueError("Use a fresh workspace directory")
    base.old.terminal_receipt(PARENT, verify=True)
    parent_protocol = base.read(PARENT / "protocol.json")
    source = (PARENT / "source.cpp").read_text(encoding="utf-8")
    if (
        parent_protocol["implementation"] != implementation_hash()
        or base.previous.digest(source) != parent_protocol["source_sha256"]
    ):
        raise ValueError("Pinned original SOURCE or verification changed")
    proposal = base.read(PARENT / "results.json")[-1]["proposal"]
    parent_tools = RepairPatchTools(PARENT / "repair-tools", source, base.CASE)
    if parent_tools.get_patch(proposal["patch_id"]) != proposal:
        raise ValueError("Latest saved parent patch changed")
    failure = parent_tools.get_result(proposal["patch_id"])
    diagnostic_folder, diagnostic, original_trace_id = cached_trace(PARENT, source)
    prior, direct = base.historical_usage()
    limits = base.remaining_budget(prior)
    budgets = base.http_json("http://127.0.0.1:8002/api/tsvc151")
    row = next(r for r in budgets["cases"] if r["id"] == base.CASE)
    effective = row["remaining_requests"] - direct
    if (
        row.get("budget_history_status") != "available"
        or limits["calls"] < 1
        or effective < limits["calls"]
        or limits["seconds"] < 20
        or limits["tokens"] < 2048
        or limits["compilation_requests"] < 2
        or limits["experiments"] < 1
        or limits["candidates"] < 1
    ):
        raise ValueError("Insufficient unchanged carried budget")
    reference = base.read(REFERENCE)
    protocol = {
        "version": base.VERSION,
        "variant": VARIANT,
        "case": base.CASE,
        "helpers": hashes(),
        "implementation": implementation_hash(),
        "source_sha256": base.previous.digest(source),
        "model": parent_protocol["model"],
        "model_path": parent_protocol["model_path"],
        "context_tokens": 24576,
        "parameters": direct_parameters(parent_protocol["parameters"]),
        **limits,
        "task_caps": CAPS,
        "carried_task_usage": prior,
        "historical_effective_remaining": effective,
        "runtime_receipt": parent_protocol["runtime_receipt"],
        "parent": str(PARENT),
        "parent_terminal_sha256": base.file_sha(PARENT / "terminal.json"),
        "parent_proposal": proposal,
        "task_contract": parent_protocol["task_contract"],
        "prior_model_analysis": parent_protocol.get("prior_model_analysis"),
        "input_recipe": failure["counterexample"]["input_recipe"],
        "trace_dispatches": 0,
        "automatic_full_validation": True,
        "system": SYSTEM,
        "compiler_reference": reference,
        "compiler_reference_sha256": base.file_sha(REFERENCE),
        "trace_origin_patch_id": original_trace_id,
        "trace_origin_candidate_sha256": diagnostic["binding"]["candidate_sha256"],
        "cached_diagnostic_directory": str(diagnostic_folder),
        "cached_diagnostic_result_sha256": base.file_sha(diagnostic_folder / "result.json"),
        "accounting": (
            "Only compilation-request cap changes12->14. Model calls16, tokens144000, "
            "time3600, experiments6, fullchecks2, lookups2 remain cumulative. "
            "Imported sealed diagnostic uses zero C++ dispatches/experiments; "
            "its metadata import conservatively consumes one request slot. "
            "The latest ASan-failing candidate is retained. Direct output and "
            "installed compiler reference are joint interventions; outcomes "
            "cannot be attributed solely to runtime trace."
        ),
    }
    output.mkdir(parents=True)
    (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
    for relative in (Path("description"), Path("patches") / proposal["patch_id"]):
        shutil.copytree(
            PARENT / "repair-tools" / relative, output / "repair-tools" / relative
        )
    shutil.copytree(diagnostic_folder, output / "diagnostic" / diagnostic_folder.name)
    if (
        RepairPatchTools(output / "repair-tools", source, base.CASE).get_patch(
            proposal["patch_id"]
        )
        != proposal
    ):
        raise ValueError("Imported current patch differs")
    write_json(output / "protocol.json", protocol)
    write_json(output / "state.json", {"status": "prepared"})
    for name, limit in (("calls", limits["calls"]), ("tools", 2 * limits["calls"] + 2)):
        CallLedger(
            output / (name + ".sqlite3"), binding=base.identity(protocol), limit=limit
        )
    entries = base.read(base.REGISTRY)["runs"] if base.REGISTRY.exists() else []
    entries.append({"path": str(output), "protocol_sha256": base.identity(protocol)})
    write_json(base.REGISTRY, {"version": 1, "runs": entries})
    for name in protocol["helpers"]:
        target = output / "implementation" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    return protocol


def initialize(folder, source, protocol, tools_ledger, deadline):
    # This path only reads sealed evidence; expired runs may replay paid records.
    # Fresh model/native dispatches retain the deadline checks in the controller.
    if not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
        raise ValueError("Invalid cached-evidence deadline")
    tools = RepairPatchTools(folder / "repair-tools", source, base.CASE)
    current = tools.get_patch(protocol["parent_proposal"]["patch_id"])
    paths = list((folder / "diagnostic").glob("*/result.json"))
    if len(paths) != 1:
        raise ValueError("Missing cached diagnostic")
    path = paths[0]
    verify_seal(path.parent)
    if base.file_sha(path) != protocol["cached_diagnostic_result_sha256"]:
        raise ValueError("Cached diagnostic changed")
    saved = base.read(path)
    if (
        not base.trace_usable(saved)
        or saved["binding"]["candidate_sha256"] != protocol["trace_origin_candidate_sha256"]
        or saved["binding"]["source_sha256"] != protocol["source_sha256"]
    ):
        raise ValueError("Cached diagnostic provenance differs")
    cached = {
        **saved,
        "compiler_invocations": 0,
        "runtime_invocations": 0,
        "compile_seconds": 0,
        "experiment_seconds": 0,
        "experiments_executed": 0,
        "compiler_work_performed": False,
        "cached_native_result": True,
        "origin_diagnostic_cost": {
            k: saved.get(k)
            for k in (
                "compiler_invocations",
                "runtime_invocations",
                "compile_seconds",
                "experiment_seconds",
            )
        },
    }
    diagnostic = base._once(
        tools_ledger,
        "runtime-values",
        {
            "cached_trace_result_sha256": protocol["cached_diagnostic_result_sha256"],
            "origin_patch_id": protocol["trace_origin_patch_id"],
            "current_patch_id": current["patch_id"],
        },
        lambda: cached,
    )
    verify_seal(folder / "repair-tools/description")
    desc = tools.describe()
    region = next(
        r for r in desc["regions"] if r["region_id"] == current["request"]["region_id"]
    )
    context = {
        "fixed_source": desc["function"],
        "environment_declarations": desc["environment_declarations"],
        "contract": protocol["task_contract"],
        "editable_region": {
            k: v
            for k, v in region.items()
            if k
            in {
                "code",
                "kind",
                "range",
                "preserved_before",
                "preserved_after",
                "visible_declarations",
                "already_declared_names",
                "replacement_rule",
            }
        },
        "initial_patch_id": protocol["trace_origin_patch_id"],
        "initial_failure": compact_result(tools.get_result(current["patch_id"])),
        "runtime_trace": diagnostic["feedback"],
        "runtime_trace_origin": {
            "patch_id": protocol["trace_origin_patch_id"],
            "candidate_sha256": protocol["trace_origin_candidate_sha256"],
        },
        "prior_model_assumptions_unverified": protocol.get("prior_model_analysis"),
        "compiler_reference": protocol["compiler_reference"],
    }
    if (folder / "context.json").exists() and base.read(folder / "context.json") != context:
        raise ValueError("Saved continuation context changed")
    write_json(folder / "context.json", context)
    return context, current, diagnostic


def configure():
    base.PARENT, base.CAPS, base.SYSTEM = PARENT, dict(CAPS), SYSTEM
    base.hashes, base.request, base.messages, base.initialize = (
        hashes,
        request,
        messages,
        initialize,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--diagnostic-only", action="store_true")
    args = parser.parse_args()
    configure()
    if args.prepare:
        prepare(args.output)
    if args.run:
        print(json.dumps(base.run(args.output, diagnostic_only=args.diagnostic_only)))
