"""One model plan choice per predeclared manual matrix control; no code synthesis."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.tsvc_context import ROOT, split_context
from eval.tsvc151.matrix_control_trial import CASES
from eval.tsvc151.model_call_ledger import CallLedger
from eval.tsvc151.source_patch_tools import file_sha, identity, read
from eval.tsvc151.trace_reference_repair import request


def run(output: Path, case: str):
    output = output.resolve()
    output.relative_to(ROOT.resolve())
    folder = output / "model" / case
    if folder.exists():
        raise ValueError("No automatic repeat of a model dispatch")
    history = read(output / "history-before-model.json")["cases"][case]
    if history["quarantined"] or history["remaining_requests"] < 1:
        raise ValueError("Historical budget does not authorize a new call")
    source_path = ROOT / "eval/tsvc151/sources" / f"{case}.cpp"
    source = source_path.read_text(encoding="utf-8")
    protocol = {
        "case": case,
        "kind": "one_call_matrix_plan_selection_development_pilot",
        "model": "qwen3.5-9b",
        "model_path": "/root/.cache/huggingface/hub/models--unsloth--Qwen3.5-9B-GGUF/"
        "snapshots/3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf",
        "context_tokens": 24576,
        "tokens": 4096,
        "calls": 1,
        "historical_remaining_before": history["remaining_requests"],
        "source_sha256": file_sha(source_path),
        "trial_code_sha256": file_sha(Path(__file__)),
        "parameters": {
            "max_tokens": 512, "temperature": 0.6, "top_p": 0.95,
            "top_k": 20, "seed": 20261113,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_object"},
        },
        "scope": "Manual generator with model plan selection, not free code generation",
        "known_control_measurements_withheld": True,
    }
    messages = [{"role": "system", "content": (
        "Choose one loop schedule for the provided C++ kernel to improve speed on "
        "Ryzen 7 7700 with GCC/Clang -O3 -mavx2 -ffp-contract=off, strict floating "
        "point. Existing aa,bb,cc,tt base allocations are disjoint, row-major "
        "float[256][256]. Preserve every observable result and per-cell FP order. "
        "Choose plan 'keep' (unchanged source) or 'interchange' (swap the two entire "
        "loop headers while keeping the body expressions and bounds unchanged). "
        "Return JSON only: {\"plan\":\"keep|interchange\",\"reason\":\"brief reason\"}. "
        "This is one call, no further edits. Do not generate code."
    )}, {"role": "user", "content": split_context(source)[1]}]
    folder.mkdir(parents=True)
    write_json(folder / "protocol.json", protocol)
    write_json(folder / "messages.json", {"messages": messages})
    ledger = CallLedger(folder / "calls.sqlite3", binding=identity(protocol), limit=1)
    reply = request(messages, protocol, ledger, "choose_plan", 0, time.time() + 180)
    write_json(folder / "response.json", reply)
    text = reply["choices"][0]["message"]["content"]
    decision = json.loads(text)
    if decision.get("plan") not in {"keep", "interchange"}:
        raise ValueError("Invalid model plan; the call is still spent")
    result = {"case": case, "decision": decision, "usage": reply.get("usage"),
              "costs": [{"seconds": row["seconds"], "status": row["status"]}
                        for row in ledger.rows()]}
    write_json(folder / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", choices=CASES, required=True)
    args = parser.parse_args()
    print(run(args.output, args.case))
