"""One declared corrective trial with actual SOURCE types and bounded JSON output."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.evidence_study import implementation_hash
from Backend.tsvc_context import ROOT
from eval.tsvc151 import last_value_repair as last
from eval.tsvc151 import trace_reference_repair as reference
from eval.tsvc151 import trace_repair_pilot as base
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.repair_patch_tools import RepairPatchTools
from eval.tsvc151.source_task_brief import relevant_contract, relevant_declarations

PARENT = ROOT / "work/value-trace-s124-20261112/run-last"
CONTEXT_ORIGIN = ROOT / "work/value-trace-s124-20261112/run-reference-final"
CAPS = {**reference.CAPS, "calls": 17, "tokens": 153600}
_LAST_HASHES, _PARSE = last.hashes, last.parse_action
SYSTEM = """Repair only the saved CURRENT C++17 replacement under the fixed SOURCE.
Actual SOURCE declarations and types are supplied. All enclosing declarations and
code before/after the editable span remain unchanged. Earlier model claims are not
facts. No target transformation is supplied. Choose a minimal real change based
on the displayed code, actual failure and measured historical observations.
Copy unique nonoverlapping old excerpts literally from CURRENT; each new excerpt
must differ. Preserve exact FP order, signed zeros, NaNs/Infs, dependencies,
bounds, aliases and observed effects. No FMA, fast-math, reassociation, stronger
alignment/restrict assumptions, helpers, macros, pragmas, IO, threads or assembly.
Return only one JSON action. Put edits before the short reason (at most 224 chars):
{"action":"revise","patch_id":"current","edits":[{"old":"CURRENT text",
"new":"changed text"}],"reason":"specific observed discrepancy"}
or {"action":"finish","reason":"specific remaining barrier"}.
Use 1..4 small edits, at most 384 characters per old/new excerpt.
Any newly early-passing saved replacement is automatically fully checked by its
identical patch ID. Every response spends a call, including invalid/truncated ones.
This is one explicitly additional corrective request. All historical costs remain.
"""


def response_format():
    reason = {"type": "string", "maxLength": 224}
    edit = {
        "type": "object",
        "properties": {
            "old": {"type": "string", "minLength": 1, "maxLength": 384},
            "new": {"type": "string", "maxLength": 384},
        },
        "required": ["old", "new"],
        "additionalProperties": False,
    }
    return {
        "type": "json_object",
        "schema": {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {
                        "action": {"const": "revise"},
                        "patch_id": {"const": "current"},
                        "edits": {
                            "type": "array",
                            "items": edit,
                            "minItems": 1,
                            "maxItems": 4,
                        },
                        "reason": reason,
                    },
                    "required": ["action", "patch_id", "edits", "reason"],
                    "additionalProperties": False,
                },
                {
                    "type": "object",
                    "properties": {"action": {"const": "finish"}, "reason": reason},
                    "required": ["action", "reason"],
                    "additionalProperties": False,
                },
            ]
        },
    }


def parse_action(text):
    action = _PARSE(text)
    if len(action.get("reason", "")) > 224:
        raise ValueError("Reason exceeds the frozen response limit")
    if action["action"] == "revise":
        edits = action["edits"]
        if not 1 <= len(edits) <= 4 or any(
            not 1 <= len(e["old"]) <= 384 or len(e["new"]) > 384 for e in edits
        ):
            raise ValueError("Edits exceed the frozen response limits")
    return action


def hashes():
    return {
        **_LAST_HASHES(),
        **{
            "eval/tsvc151/" + name: base.file_sha(ROOT / "eval/tsvc151" / name)
            for name in ("typed_value_repair.py", "source_task_brief.py")
        },
    }


def configure():
    # Process-local adaptation only; all previously frozen modules stay byte-identical.
    reference.CAPS = dict(CAPS)
    reference.configure()
    last.SYSTEM, last.hashes, last.parse_action = SYSTEM, hashes, parse_action


def remaining_budget(prior):
    left = {k: CAPS[k] - prior.get(k, 0) for k in CAPS}
    if any(v < 0 for v in left.values()):
        raise ValueError("Historical resource cap exceeded; never reset usage")
    return left


def build_prompt(desc, current, region, contract, failure, context, docs, left, facts):
    return "\n".join(
        [
            "Relevant fixed SOURCE globals (already exist, not editable):",
            "```cpp",
            *facts["declarations"],
            "```",
            "Canonical SOURCE types, from the trusted SOURCE AST:",
            json.dumps(facts["types"], sort_keys=True),
            "Exact editable SOURCE span: " + json.dumps(region["range"]),
            last.build_prompt(
                desc["function"],
                current,
                region,
                contract,
                failure,
                context["runtime_trace"],
                docs,
            ),
            "Remaining resources for this single corrective trial:",
            json.dumps({**left, "context_tokens": 24576}, sort_keys=True),
        ]
    )


def prepare(output):
    configure()
    output = Path(output).resolve()
    coordination = ROOT / "work/value-trace-coordination"
    coordination.mkdir(parents=True, exist_ok=True)
    with base.old.lock(coordination):
        if output.exists() or not output.is_relative_to(ROOT):
            raise ValueError("Use a fresh workspace directory")
        for folder in (PARENT, CONTEXT_ORIGIN):
            base.old.terminal_receipt(folder, verify=True)
        parent = base.read(PARENT / "protocol.json")
        origin = base.read(CONTEXT_ORIGIN / "protocol.json")
        source = (PARENT / "source.cpp").read_text(encoding="utf-8")
        if (
            parent["implementation"] != implementation_hash()
            or origin["implementation"] != implementation_hash()
            or source != (CONTEXT_ORIGIN / "source.cpp").read_text(encoding="utf-8")
        ):
            raise ValueError("Core verification or SOURCE changed")
        current = base.read(PARENT / "results.json")[-1]["proposal"]
        tools = RepairPatchTools(PARENT / "repair-tools", source, base.CASE)
        if tools.get_patch(current["patch_id"]) != current:
            raise ValueError("Current saved replacement changed")
        failure, desc = tools.get_result(current["patch_id"]), tools.describe()
        region = next(
            r for r in desc["regions"] if r["region_id"] == current["request"]["region_id"]
        )
        prior, direct = base.historical_usage()
        left = remaining_budget(prior)
        budgets = base.http_json("http://127.0.0.1:8002/api/tsvc151")
        row = next(r for r in budgets["cases"] if r["id"] == base.CASE)
        if (
            row.get("budget_history_status") != "available"
            or left["calls"] != 1
            or left["tokens"] < 4096
            or left["seconds"] < 20
            or any(
                left[k] < 1 for k in ("compilation_requests", "experiments", "candidates")
            )
            or row["remaining_requests"] - direct < 1
        ):
            raise ValueError("No historical budget for exactly one corrective request")
        facts = relevant_declarations(source, current["request"]["replacement"])
        contract = relevant_contract(origin["task_contract"], facts)
        context = base.read(CONTEXT_ORIGIN / "context.json")
        prompt = build_prompt(
            desc,
            current,
            region,
            contract,
            failure,
            context,
            origin["compiler_reference"],
            left,
            facts,
        )
        parameters = reference.direct_parameters(parent["parameters"])
        parameters["response_format"] = response_format()
        protocol = {
            "version": base.VERSION,
            "variant": "source-types-and-bounded-response-corrective-v1",
            "case": base.CASE,
            "helpers": hashes(),
            "implementation": implementation_hash(),
            "source_sha256": base.previous.digest(source),
            "model": parent["model"],
            "model_path": parent["model_path"],
            "context_tokens": 24576,
            "parameters": parameters,
            **left,
            "task_caps": CAPS,
            "carried_task_usage": prior,
            "parent": str(PARENT),
            "parent_terminal_sha256": base.file_sha(PARENT / "terminal.json"),
            "context_origin": str(CONTEXT_ORIGIN),
            "context_terminal_sha256": base.file_sha(CONTEXT_ORIGIN / "terminal.json"),
            "parent_proposal": current,
            "task_contract": contract,
            "unchanged_native_contract": origin["task_contract"],
            "source_facts": facts,
            "compiler_reference": origin["compiler_reference"],
            "automatic_full_validation": True,
            "runtime_receipt": parent["runtime_receipt"],
            "system": SYSTEM,
            "accounting": (
                "One additional request explicitly authorized as continuation; task caps "
                "16->17 calls and 144000->153600 tokens only. All historical usage "
                "retained. Fixes missing global types and irrelevant matrix context "
                "in last plain input; "
                "bounds reason/edits through schema. Cached observations are historical, "
                "zero new native work. All SOURCE and native gates unchanged; "
                "no manual math fix."
            ),
            "response_format_documentation": (
                "https://github.com/ggml-org/llama.cpp/blob/60081bb2b/tools/server/README.md"
            ),
        }
        model_messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ]
        rendered = base.old.http_json(
            base.old.API + "/apply-template",
            {
                "messages": model_messages,
                "add_generation_prompt": True,
                "chat_template_kwargs": parameters["chat_template_kwargs"],
            },
        )["prompt"]
        count = len(
            base.old.http_json(
                base.old.API + "/tokenize",
                {
                    "content": rendered,
                    "add_special": False,
                },
            )["tokens"]
        )
        parameters["max_tokens"] = last.output_budget(count, left["tokens"])
        if count + parameters["max_tokens"] > 24576:
            raise ValueError("Corrected prompt exceeds unchanged context")
        protocol["preflight_prompt_tokens"] = count
        output.mkdir(parents=True)
        (output / "source.cpp").write_bytes((PARENT / "source.cpp").read_bytes())
        (output / "prompt.txt").write_text(prompt, encoding="utf-8")
        protocol["prompt_sha256"] = base.file_sha(output / "prompt.txt")
        for relative in (Path("description"), Path("patches") / current["patch_id"]):
            shutil.copytree(
                PARENT / "repair-tools" / relative, output / "repair-tools" / relative
            )
        write_json(output / "protocol.json", protocol)
        write_json(output / "state.json", {"status": "prepared"})
        for name, limit in (("calls", 1), ("tools", 2)):
            CallLedger(
                output / (name + ".sqlite3"), binding=base.identity(protocol), limit=limit
            )
        registry = base.read(base.REGISTRY)
        registry["runs"].append(
            {"path": str(output), "protocol_sha256": base.identity(protocol)}
        )
        write_json(base.REGISTRY, registry)
        for name in protocol["helpers"]:
            target = output / "implementation" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        return protocol


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare(args.output)
    if args.run:
        configure()
        print(json.dumps(last.run(args.output)))
