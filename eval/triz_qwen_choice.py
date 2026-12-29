"""Choose one archived Family17 proposal per case using a local blind Qwen pilot."""

import argparse
import hashlib
import json
import time
from fractions import Fraction
from pathlib import Path

from Backend.atomic_json import write_json
from eval.triz_schedule_replay import audit
from eval.tsvc151.catalog_history import snapshot
from eval.tsvc151.checked_plan import MODEL, MODEL_PATH, http_json
from eval.tsvc151.model_call_ledger import CallLedger

API = "http://127.0.0.1:8081"
CONTEXT = 24576
SEED = 20261117
CASE_CAP = 5
MAX_OUTPUT = 512
MAX_PROMPT = 8192
CALL_TIMEOUT = 100
MARKER = b"// ISAC_TSVC_KERNEL_BEGIN\n"
SYSTEM = (
    "Choose one provided C++17 transformation likely to improve runtime over the "
    "original on both GCC and Clang for the stated x86-64 setup. Work from the code. "
    "Consider memory locality, dependence chains, likely compiler vectorization "
    "and transformation overhead. Keep original float32 operation order and "
    "memory contract; no reassociation or FMA. The budget allows exactly one "
    "choice. Return a JSON object with choice_id and a short code-based reason."
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_payload(case, source, candidates):
    """Use a reproducible permutation with neutral presentation labels."""
    order = sorted(
        range(len(candidates)), key=lambda i: digest(f"{SEED}:{case}:{i}".encode())
    )
    choices = {chr(65 + i): candidates[index] for i, index in enumerate(order)}
    packet = {
        "setup": (
            "Ryzen 7 7700, GCC 12.2 and Clang 14.0.6, C++17 -O3 -mavx2 "
            "-ffp-contract=off -fopenmp-simd. Matrices are 256 by 256 float32 "
            "elements in row-major order. TSVC named buffers are disjoint."
        ),
        "original_code": source,
        "candidate_kernels": [
            {"choice_id": label, "code": data["code"]} for label, data in choices.items()
        ],
    }
    schema = {
        "type": "object",
        "properties": {
            "choice_id": {"enum": list(choices)},
            "reason": {"type": "string", "minLength": 1, "maxLength": 600},
        },
        "required": ["choice_id", "reason"],
        "additionalProperties": False,
    }
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(packet)},
        ],
        "response_format": {"type": "json_object", "schema": schema},
        "chat_template_kwargs": {"enable_thinking": False},
        "temperature": 0,
        "seed": SEED,
        "stream": False,
        "max_tokens": MAX_OUTPUT,
        "cache_prompt": False,
    }
    mapping = {
        label: {key: value for key, value in entry.items() if key != "code"}
        for label, entry in choices.items()
    }
    return payload, mapping


def prepare(archive, output):
    archive_protocol = read(archive / "protocol.json")
    cohort = [row for row in archive_protocol["cases"] if len(row["proposals"]) > 1]
    if (
        archive_protocol["version"] != "family17-bounded-search-v1"
        or len(cohort) != CASE_CAP
    ):
        raise ValueError("Unexpected archive or multi-candidate cohort")
    binding = identity(archive_protocol)
    packets = []
    for row in cohort:
        case = row["case"]
        source = (archive / case / "candidate-0/full/source.cpp").read_bytes()
        if digest(source) != row["source_sha256"] or MARKER not in source:
            raise ValueError(f"Archived source bytes changed for {case}")
        shared = source.partition(MARKER)[0] + MARKER
        choices = []
        for i, proposal in enumerate(row["proposals"]):
            folder = archive / case / f"candidate-{i}/full"
            manifest = read(folder / "manifest.json")
            candidate = (folder / "candidate.cpp").read_bytes()
            headers = "".join(
                f"#include <{header}>\n" for header in proposal["request"]["headers"]
            ).encode()
            if (
                manifest["source_sha256"] != row["source_sha256"]
                or manifest["candidate_sha256"] != digest(candidate)
                or not candidate.startswith(headers + shared)
            ):
                raise ValueError(f"Archived candidate bytes changed for {case}/{i}")
            choices.append(
                {
                    "proposal_id": proposal["proposal_id"],
                    "candidate_sha256": digest(candidate),
                    "code": (headers + candidate[len(headers + shared) :]).decode(),
                }
            )
        payload, mapping = build_payload(case, source.decode(), choices)
        packets.append(
            {
                "version": "triz-qwen-blind-choice-v1",
                "case": case,
                "archive_protocol_sha256": binding,
                "source_sha256": row["source_sha256"],
                "mapping": mapping,
                "payload": payload,
                "implementation_sha256": digest(Path(__file__).read_bytes()),
                "calls": 1,
            }
        )
    output.mkdir(parents=True, exist_ok=False)
    for packet in packets:
        folder = output / packet["case"]
        folder.mkdir()
        write_json(folder / "protocol.json", packet)
        CallLedger(folder / "calls.sqlite3", binding=identity(packet), limit=1)
    write_json(
        output / "campaign.json",
        {
            "version": "triz-qwen-blind-choice-v1",
            "archive_protocol_sha256": binding,
            "cases": [p["case"] for p in packets],
            "protocol_sha256": {p["case"]: identity(p) for p in packets},
            "max_calls": CASE_CAP,
        },
    )


def _service():
    props = http_json(API + "/props", timeout=8)
    observed = {
        "model_alias": props.get("model_alias"),
        "model_path": props.get("model_path"),
        "context": props.get("default_generation_settings", {}).get("n_ctx"),
        "model_ftype": props.get("model_ftype"),
        "build_info": props.get("build_info"),
    }
    if (observed["model_alias"], observed["model_path"], observed["context"]) != (
        MODEL,
        MODEL_PATH,
        CONTEXT,
    ):
        raise RuntimeError("Expected pinned local Qwen3.5-9B with 24576 context")
    slots = http_json(API + "/slots", timeout=8)
    if not slots or any(slot.get("is_processing") is not False for slot in slots):
        raise RuntimeError("Model slot unavailable for exclusive pilot")
    return observed


def _budget(packet):
    historical = snapshot()
    case = historical["cases"][packet["case"]]
    if (
        not historical["audit"]["complete"]
        or case["quarantined"]
        or case["remaining_requests"] < 1
    ):
        raise RuntimeError(f"Historical budget unavailable for {packet['case']}")
    return case


def dispatch(packet, ledger, expected_service):
    payload = packet["payload"]
    template = {
        "messages": payload["messages"],
        "add_generation_prompt": True,
        "chat_template_kwargs": payload["chat_template_kwargs"],
    }
    rendered = http_json(API + "/apply-template", template, timeout=8)["prompt"]
    tokens = http_json(
        API + "/tokenize", {"content": rendered, "add_special": False}, timeout=8
    )["tokens"]
    if len(tokens) > MAX_PROMPT:
        raise ValueError("Prompt exceeds the fixed pilot resource cap")
    if _service() != expected_service:
        raise RuntimeError("Model identity changed during the pilot")
    ticket = ledger.reserve("choose", payload)
    started = time.monotonic()
    try:
        reply = http_json(API + "/v1/chat/completions", payload, timeout=CALL_TIMEOUT)
    except Exception as exc:
        ledger.finish(
            ticket, status="uncertain", error=str(exc), seconds=time.monotonic() - started
        )
        raise RuntimeError("Model call reserved but response uncertain") from exc
    status = "success" if isinstance(reply, dict) else "failure"
    ledger.finish(ticket, status=status, response=reply, seconds=time.monotonic() - started)


def parse_choice(reply, mapping):
    choices = reply["choices"]
    if len(choices) != 1 or choices[0]["finish_reason"] != "stop":
        raise ValueError("Require one complete choice")
    message = choices[0]["message"]
    if message.get("refusal"):
        raise ValueError("Model refused to choose")

    def unique_pairs(pairs):
        fields = dict(pairs)
        if len(pairs) != len(fields):
            raise ValueError("Duplicate response field")
        return fields

    value = json.loads(message["content"], object_pairs_hook=unique_pairs)
    if not isinstance(value, dict):
        raise ValueError("Require exactly one choice ID and reason")
    if set(value) != {"choice_id", "reason"} or value["choice_id"] not in mapping:
        raise ValueError("Unknown choice or invalid response fields")
    if not isinstance(value["reason"], str) or not 1 <= len(value["reason"]) <= 600:
        raise ValueError("Require one short reason")
    return value


def _packets(output):
    campaign = read(output / "campaign.json")
    cases = campaign["cases"]
    if len(cases) != CASE_CAP or len(set(cases)) != CASE_CAP:
        raise ValueError("Frozen pilot must contain five distinct cases")
    for case in cases:
        folder = output / case
        packet = read(folder / "protocol.json")
        binding = identity(packet)
        if binding != campaign["protocol_sha256"][case] or packet["case"] != case:
            raise ValueError(f"Frozen model protocol changed for {case}")
        yield packet, CallLedger(folder / "calls.sqlite3", binding=binding, limit=1)


def run(output):
    packets = list(_packets(output))
    if any(ledger.rows() for _, ledger in packets):
        raise RuntimeError("A call is already reserved; use score to inspect the pilot")
    implementation = digest(Path(__file__).read_bytes())
    if any(packet["implementation_sha256"] != implementation for packet, _ in packets):
        raise ValueError("Model pilot implementation changed after prepare")
    service = _service()
    with (output / "started.json").open("x", encoding="utf-8") as stream:
        json.dump({"started_unix": time.time(), "model_runtime": service}, stream, indent=2)
    for packet, ledger in packets:
        budget = _budget(packet)
        folder = output / packet["case"]
        write_json(folder / "budget-before.json", budget)
        dispatch(packet, ledger, service)
        row = ledger.rows()[0]
        print(f"{packet['case']} {row['status']} {row['seconds']:.2f}s", flush=True)


def score(archive, output):
    audited = audit(archive)
    results = []
    random_expected = Fraction()
    for packet, ledger in _packets(output):
        case = packet["case"]
        if packet["archive_protocol_sha256"] != audited["protocol_sha256"]:
            raise ValueError("Archive protocol changed after freezing the pilot")
        candidates = audited["cases"][case]
        by_id = {row["proposal_id"]: row for row in candidates}
        if {
            data["proposal_id"]: data["candidate_sha256"]
            for data in packet["mapping"].values()
        } != {proposal_id: data["candidate_sha256"] for proposal_id, data in by_id.items()}:
            raise ValueError(
                "Pilot choices do not exactly match audited archived candidates"
            )
        (call,) = ledger.rows() or ({"status": "not_dispatched"},)
        status = call["status"]
        reply = call.get("response")
        decision, selected, error = None, None, call.get("error")
        if status == "success":
            try:
                decision = parse_choice(reply, packet["mapping"])
                selected = by_id[packet["mapping"][decision["choice_id"]]["proposal_id"]]
            except (TypeError, ValueError, KeyError) as exc:
                status, error = "invalid_choice", str(exc)
        winners = sum(row["timing_confirmed"] for row in candidates)
        random_expected += Fraction(winners, len(candidates))
        results.append(
            {
                "case": case,
                "status": status,
                "error": error,
                "model_choice": decision,
                "model_candidate": selected,
                "generator_first": candidates[0],
                "wins_available": winners,
                "candidate_count": len(candidates),
                "usage": reply.get("usage") if isinstance(reply, dict) else None,
                "model_seconds": call.get("seconds"),
            }
        )
    report = {
        "scope": "Outcome-blind choice with retrospective timing replay",
        "archive_protocol_sha256": audited["protocol_sha256"],
        "results": results,
        "model_requests_reserved": sum(
            row["status"] != "not_dispatched" for row in results
        ),
        "model_valid_choices": sum(row["model_candidate"] is not None for row in results),
        "model_wins": sum(
            bool((row["model_candidate"] or {}).get("timing_confirmed")) for row in results
        ),
        "generator_first_wins": sum(
            row["generator_first"]["timing_confirmed"] for row in results
        ),
        "uniform_random_wins_expected": str(random_expected),
        "oracle_wins": sum(row["wins_available"] > 0 for row in results),
        "native_runs_this_pilot": 0,
        "known_total_tokens": sum(
            (row["usage"] or {}).get("total_tokens", 0) for row in results
        ),
        "unknown_token_calls": sum(
            row["status"] != "not_dispatched" and "total_tokens" not in (row["usage"] or {})
            for row in results
        ),
        "model_call_seconds": sum(row["model_seconds"] or 0 for row in results),
    }
    write_json(output / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run", "score"))
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.archive, args.output)
    elif args.command == "run":
        run(args.output)
    else:
        report = score(args.archive, args.output)
        print(json.dumps({k: v for k, v in report.items() if k != "results"}))


if __name__ == "__main__":
    main()
