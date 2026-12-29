"""Explicit context budgets and deterministic feedback for source-bound experiments.

The old request modules remain unchanged so archived runs retain their helper hashes.
Compaction changes only the next model input; callers keep complete raw turn journals.
"""

from __future__ import annotations

import copy
import json
import math
import time

from eval.tsvc151 import experiment_agent as old

_DIAGNOSTIC_KEYS = {"diagnostics", "stderr", "stdout", "traceback", "policy_error", "error"}
_EXACT_KEYS = {
    "counterexample",
    "counterexamples",
    "inputs",
    "explicit_inputs",
    "explicit_results",
    "replay",
    "replay_inputs",
    "witness",
    "witnesses",
}


def _positive_integer(value, name):
    if type(value) is not int or value < 1:
        raise ValueError(name + " must be an explicit positive integer")
    return value


def request(messages, protocol, ledger, stage, used_tokens, deadline):
    """Dispatch once under the frozen context, total-token and wall-time limits."""
    context = _positive_integer(protocol.get("context_tokens"), "context_tokens")
    total = _positive_integer(protocol.get("tokens"), "tokens")
    parameters = protocol["parameters"]
    output = _positive_integer(parameters.get("max_tokens"), "parameters.max_tokens")
    if type(used_tokens) is not int or used_tokens < 0:
        raise ValueError("used_tokens must be a nonnegative integer")
    if not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
        raise ValueError("deadline must be a finite absolute time")
    if "model" in parameters or "messages" in parameters:
        raise ValueError("Generation parameters cannot override model or messages")
    model = protocol.get("model", old.MODEL)
    model_path = protocol.get("model_path", old.MODEL_PATH)
    payload = {**parameters, "model": model, "messages": messages}
    # Replaying an already recorded answer never consumes a new model call. A
    # reserved/uncertain call raises here before even the preflight is repeated.
    saved = ledger.success(stage, payload)
    if saved is not None:
        return saved

    def time_left():
        left = deadline - time.time()
        if left <= 0:
            raise ValueError("Wall time budget exhausted before dispatch")
        return left

    def http(path, value=None):
        return old.http_json(old.API + path, value, timeout=min(30, time_left()))

    rendered = http(
        "/apply-template", {"messages": messages, "add_generation_prompt": True}
    )["prompt"]
    count = len(http("/tokenize", {"content": rendered, "add_special": False})["tokens"])
    estimate = count + output
    if estimate > context:
        raise ValueError(
            f"Context token budget exhausted before dispatch: prompt={count}, "
            f"reserved_output={output}, required={estimate}, context={context}"
        )
    if used_tokens + estimate > total:
        raise ValueError(
            f"Total token budget exhausted before dispatch: used={used_tokens}, "
            f"reserved_call={estimate}, total={total}"
        )
    props = http("/props")
    if (
        props.get("model_alias") != model
        or props.get("model_path") != model_path
        or props.get("default_generation_settings", {}).get("n_ctx") != context
    ):
        raise RuntimeError("Wrong model or context for frozen protocol")
    if any(slot.get("is_processing") for slot in http("/slots")):
        raise RuntimeError("Model occupied")
    left = time_left()
    ticket = ledger.reserve(stage, payload)
    started = time.monotonic()
    try:
        reply = old.http_json(old.API + "/v1/chat/completions", payload, timeout=left)
    except Exception as error:
        ledger.finish(
            ticket, status="uncertain", error=str(error), seconds=time.monotonic() - started
        )
        raise RuntimeError("Uncertain model call: automatic retry forbidden") from error
    ledger.finish(
        ticket, status="success", response=reply, seconds=time.monotonic() - started
    )
    return reply


def bounded_feedback(result, *, diagnostic_chars=1200):
    """Bound compiler prose while preserving exact replay evidence and identifiers.

    No numeric operations or model-written summaries replace counterexample data.
    Paths and truncation lengths point back to callers' complete raw result files.
    """
    if type(diagnostic_chars) is not int or diagnostic_chars < 128:
        raise ValueError("diagnostic_chars must be an integer of at least 128")
    if not isinstance(result, dict):
        raise ValueError("Feedback result must be a JSON object")
    truncations = []
    marker = "\n...[diagnostic truncated; see artifact]...\n"

    def visit(value, path="", diagnostic=False):
        if isinstance(value, dict):
            return {
                key: (
                    copy.deepcopy(child)
                    if key in _EXACT_KEYS
                    else visit(
                        child,
                        path + ("." if path else "") + key,
                        diagnostic or key in _DIAGNOSTIC_KEYS,
                    )
                )
                for key, child in value.items()
            }
        if isinstance(value, list):
            return [
                visit(child, f"{path}[{index}]", diagnostic)
                for index, child in enumerate(value)
            ]
        if diagnostic and isinstance(value, str) and len(value) > diagnostic_chars:
            available = diagnostic_chars - len(marker)
            head = available * 3 // 4
            tail = available - head
            shortened = value[:head] + marker + value[-tail:]
            truncations.append(
                {
                    "path": path,
                    "original_characters": len(value),
                    "retained_characters": len(shortened),
                }
            )
            return shortened
        return copy.deepcopy(value)

    copied = visit(result)
    if truncations:
        copied["feedback_truncations"] = [
            *copied.get("feedback_truncations", []),
            *truncations,
        ]
    return copied


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _patch_id(row):
    for container in (row, row.get("action", {}), row.get("result", {})):
        if isinstance(container, dict) and container.get("patch_id") is not None:
            return container["patch_id"]
    return None


def _source_origin(row):
    keys = {
        "case",
        "source_sha256",
        "oracle_sha256",
        "region_id",
        "region_sha256",
        "binding",
        "source_origin",
    }
    return {
        key: copy.deepcopy(value)
        for container in (row, row["result"])
        for key, value in container.items()
        if key in keys
    }


def _witnesses(value, path="result"):
    if isinstance(value, dict):
        found = []
        for key, child in value.items():
            child_path = path + "." + key
            if key in {"counterexample", "counterexamples"} and child:
                found.append({"path": child_path, "counterexample": copy.deepcopy(child)})
            elif isinstance(child, (dict, list)):
                found.extend(_witnesses(child, child_path))
        return found
    if isinstance(value, list):
        return [
            witness
            for index, child in enumerate(value)
            for witness in _witnesses(child, f"{path}[{index}]")
        ]
    return []


def build_messages(system, context, history):
    """Retain immutable task input, one recent exchange and sourced older evidence.

    History rows are ``{turn, action:dict, result:dict, remaining, patch_id?}``.
    Earlier proposals are dropped except for the one producing the retained witness.
    Exact latest counterexample evidence survives later lookups or successful probes;
    its action, source origin and patch ID remain attached to explain that witness.
    Model reasoning and unrelated earlier proposals are not copied into the summary.
    """
    if not isinstance(system, str) or not isinstance(context, (str, dict)):
        raise ValueError("Expected system text and immutable context text/object")
    if not isinstance(history, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("action"), dict)
        or not isinstance(row.get("result"), dict)
        for row in history
    ):
        raise ValueError("History rows require JSON action and result objects")
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": context if isinstance(context, str) else _json(context),
        },
    ]
    if not history:
        return messages
    earlier = []
    for row in history[:-1]:
        earlier.append(
            {
                "turn": row.get("turn"),
                "action": row["action"].get("action"),
                "status": row["result"].get("status"),
                "patch_id": _patch_id(row),
                "artifact_directory": row["result"].get("artifact_directory"),
            }
        )
    memory = {"earlier_attempts": earlier}
    if not _witnesses(history[-1]["result"]):
        for row in reversed(history[:-1]):
            evidence = _witnesses(row["result"])
            if evidence:
                memory["preserved_counterexample"] = {
                    "turn": row.get("turn"),
                    "patch_id": _patch_id(row),
                    "action": copy.deepcopy(row["action"]),
                    "source_origin": _source_origin(row),
                    "evidence": evidence,
                    "scope": "Historical evidence for that patch, not the current patch.",
                }
                break
    if earlier or "preserved_counterexample" in memory:
        messages.append({"role": "user", "content": _json(memory)})
    latest = history[-1]
    messages.extend(
        [
            {"role": "assistant", "content": _json(latest["action"])},
            {
                "role": "user",
                "content": _json(
                    {
                        "turn": latest.get("turn"),
                        "result": bounded_feedback(latest["result"]),
                        "remaining": latest.get("remaining"),
                        "patch_id": _patch_id(latest),
                    }
                ),
            },
        ]
    )
    return messages
