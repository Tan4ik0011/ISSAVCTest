"""Model dispatch with a single absolute deadline across all preflight HTTP calls."""

from __future__ import annotations

import time

from eval.tsvc151 import experiment_agent as old


def request(messages, protocol, ledger, stage, used_tokens, deadline):
    payload = {"model": old.MODEL, "messages": messages, **protocol["parameters"]}
    saved = ledger.success(stage, payload)
    if saved is not None:
        return saved

    def http(path, value=None):
        left = deadline - time.time()
        if left <= 0:
            raise ValueError("Wall time budget exhausted before dispatch")
        return old.http_json(old.API + path, value, timeout=min(30, left))

    rendered = http(
        "/apply-template", {"messages": messages, "add_generation_prompt": True}
    )["prompt"]
    count = len(http("/tokenize", {"content": rendered, "add_special": False})["tokens"])
    estimate = count + payload["max_tokens"]
    if estimate > 16384 or used_tokens + estimate > protocol["tokens"]:
        raise ValueError("Context or total token budget exhausted before dispatch")
    props = http("/props")
    if (
        props.get("model_alias") != old.MODEL
        or props.get("model_path") != old.MODEL_PATH
        or props.get("default_generation_settings", {}).get("n_ctx") != 16384
    ):
        raise RuntimeError("Wrong model or context")
    if any(s.get("is_processing") for s in http("/slots")):
        raise RuntimeError("Model occupied")
    left = deadline - time.time()
    if left <= 0:
        raise ValueError("Wall time budget exhausted before dispatch")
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
