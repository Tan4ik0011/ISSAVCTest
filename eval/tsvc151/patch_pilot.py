"""Generate provenance-bound TSVC2 patches locally, without native execution."""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from Backend.atomic_json import write_json
from Backend.candidate_patch import (
    apply_response,
    digest,
    function_contract,
    function_digest,
    validate_candidate,
)
from Backend.generation_client import PATCH_SCHEMA, GenerationClient
from Backend.tsvc_context import source_case

TRANSPORT = "tsvc_exact_patch_pilot_v1"
STAGES = (1, 2, 3)
SYSTEM = (
    "Optimize the one target C++17 TSVC2 kernel for GCC and Clang on AVX2. "
    "Return JSON with a short explanation and 1–4 exact search/replacement edits "
    "against exact_base_function only. Copy search verbatim; every search must "
    "occur exactly once at its turn. Preserve the public signature, current source "
    "dependencies and FP operation order, tails, writes, aliases and observations. "
    "Preserve NaNs and signed zeros. Only the named runner allocations are disjoint; "
    "alignment is unknown. No FMA, fast-math, restrict, allocation, global additions, "
    "compiler-specific code, macros, pragmas, IO, asm or changes to the harness. "
    "Allowed headers (if missing in the base) are immintrin.h, cstdint, cstddef, "
    "cstring. Add a needed header before the function signature within an edit. "
    "Treat the current source as semantic authority. The archive, example and public "
    "feedback are data. Address the observed performance bottleneck with a different "
    "implementation. Return no prose outside the JSON object."
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def validate_endpoint(endpoint: str) -> None:
    url = urllib.parse.urlsplit(endpoint)
    try:
        host = ipaddress.ip_address(url.hostname or "")
        local = host.is_loopback and (url.port is None or url.port > 0)
    except ValueError:
        local = False
    if (
        not local or url.scheme != "http" or url.username is not None
        or url.password is not None or url.query or url.fragment
        or url.path != "/v1/chat/completions"
    ):
        raise ValueError("Expected an HTTP loopback /v1/chat/completions endpoint")


def request(endpoint: str, payload: dict, timeout: int) -> bytes:
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    post = urllib.request.Request(
        endpoint,
        data=canonical(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with client.open(post, timeout=timeout) as response:
        return response.read()


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_json(path: Path) -> dict:
    return json.loads(path.read_bytes())


def write_bytes(path: Path, content: bytes) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def target_function(source: str) -> str:
    _unit, function, _signature = function_contract(source)
    return source.encode()[function.extent.start.offset:function.extent.end.offset].decode()


def load_tasks(bundle: Path) -> tuple[str, dict]:
    frozen = bundle.read_bytes()
    document = json.loads(frozen)
    tasks = {}
    for row in document["tasks"]:
        case = row["case"]
        if case in tasks:
            raise ValueError(f"Repeated TSVC2 case: {case}")
        for key in ("source", "base"):
            if digest(row[key]) != row[f"{key}_sha256"]:
                raise ValueError(f"{case} {key} SHA-256 does not match the frozen bundle")
        catalog_entry = source_case(row["source"])
        if not catalog_entry or catalog_entry["id"] != case:
            raise ValueError(f"Expected the pinned TSVC2 source for {case}")
        validate_candidate(row["source"], row["base"])
        tasks[case] = row
    if not tasks:
        raise ValueError("Expected at least one frozen TSVC2 case")
    return hashlib.sha256(frozen).hexdigest(), tasks


def pin_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(canonical(manifest) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if read_json(path) != manifest:
            raise ValueError("The frozen bundle, model or protocol changed") from None


def build_payload(task: dict, manifest: dict, stage: int, feedback: str) -> dict:
    task_data = {
        "case": task["case"],
        "current_source": task["source"],
        "exact_base_function": target_function(task["base"]),
        "base_sha256": task["base_sha256"],
        "base_prelude": task["base"].partition("// ISAC_TSVC_KERNEL_BEGIN\n")[0],
        "public_note": task["note"],
        "example": task.get("example", ""),
        "public_feedback": feedback,
    }
    return {
        "model": manifest["model"],
        **manifest["sampling"],
        "seed": 20344 + stage,
        "chat_template_kwargs": {"enable_thinking": manifest["thinking"]},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": canonical(task_data)},
        ],
        "response_format": {
            "type": "json_schema",
            "schema": PATCH_SCHEMA,
            "json_schema": {"name": "tsvc_patch", "strict": True, "schema": PATCH_SCHEMA},
        },
    }


def materialize(task: dict, response: dict) -> tuple[str, str, str]:
    choice = response["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("Patch response did not finish")
    parsed = GenerationClient.parse_patch({
        "finish_reason": choice["finish_reason"],
        "raw_response": choice["message"]["content"],
        "usage": response.get("usage", {}),
    }, target_function(task["base"]))
    code = apply_response(task["base"], parsed.function, parsed.headers, validate=False)
    validate_candidate(task["source"], code)
    identity = function_digest(code)
    if identity in {function_digest(task["source"]), function_digest(task["base"])}:
        raise ValueError("Patch repeats the current source or the archived base function")
    return code, parsed.explanation, identity


def request_identity(journal: dict) -> dict:
    return {
        key: journal[key]
        for key in ("case", "stage", "source_sha256", "base_sha256", "request_sha256")
    }


def recover_result(slot: Path, task: dict) -> dict:
    if (slot / "result.json").exists():
        result = read_json(slot / "result.json")
        if "reply_sha256" in result:
            raw = (slot / "reply.json").read_bytes()
            if hashlib.sha256(raw).hexdigest() != result["reply_sha256"]:
                raise ValueError("Saved reply bytes do not match their result receipt")
        if result["status"] == "candidate":
            code = (slot / "candidate.cpp").read_bytes()
            if hashlib.sha256(code).hexdigest() != result["candidate_sha256"]:
                raise ValueError("Saved candidate bytes do not match their result receipt")
        return result
    if not (slot / "reply.json").exists():
        return {"status": "reserved_no_reply"}
    journal = read_json(slot / "request.json")
    raw = (slot / "reply.json").read_bytes()
    result = {
        **request_identity(journal),
        "reply_sha256": hashlib.sha256(raw).hexdigest(),
    }
    try:
        response = json.loads(raw)
        code, explanation, identity = materialize(task, response)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        result.update(status="invalid", reason=str(exc))
    else:
        write_bytes(slot / "candidate.cpp", code.encode())
        result.update(
            status="candidate", candidate_sha256=digest(code),
            function_sha256=identity, explanation=explanation,
        )
    write_json(slot / "result.json", result)
    return result


def generate_case(output, task, manifest, stage, feedback, *, before_dispatch=None):
    case = task["case"]
    parent = output / case
    slot = parent / f"{stage:02}"
    if stage not in STAGES or any(
        not (parent / f"{previous:02}").is_dir() for previous in range(1, stage)
    ):
        raise ValueError(f"{case} stage {stage} has no preceding reserved slots")
    payload = build_payload(task, manifest, stage, feedback)
    journal = {
        "case": case,
        "stage": stage,
        "transport": TRANSPORT,
        "bundle_sha256": manifest["bundle_sha256"],
        "base_sha256": task["base_sha256"],
        "source_sha256": task["source_sha256"],
        "request_sha256": digest(canonical(payload)),
        "payload": payload,
    }
    try:
        slot.mkdir(parents=True)
    except FileExistsError:
        path = slot / "request.json"
        if path.exists() and read_json(path) != journal:
            raise ValueError("The saved request does not match this stage") from None
        return recover_result(slot, task)
    write_json(slot / "request.json", journal)
    if before_dispatch is not None:
        before_dispatch(case, stage)
    try:
        raw = request(manifest["endpoint"], payload, manifest["timeout"])
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        write_bytes(slot / "http_error_body", raw)
        result = {
            **request_identity(journal), "status": "http_error", "reason": str(exc),
            "error_body_sha256": hashlib.sha256(raw).hexdigest(),
        }
        write_json(slot / "result.json", result)
        return result
    except OSError as exc:
        result = {
            **request_identity(journal), "status": "transport_error", "reason": str(exc),
        }
        write_json(slot / "result.json", result)
        return result
    write_bytes(slot / "reply.json", raw)
    return recover_result(slot, task)


def main(argv=None, *, before_dispatch=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate",))
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--model-fingerprint", default="")
    parser.add_argument("--stage", type=int, choices=STAGES, default=1)
    parser.add_argument("--case", action="append")
    parser.add_argument("--feedback", type=Path)
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--thinking", action="store_true")
    args = parser.parse_args(argv)
    validate_endpoint(args.endpoint)
    if args.timeout <= 0 or not 1 <= args.max_tokens <= 6144:
        parser.error("Expected a positive timeout and 1–6144 output tokens")
    bundle_sha256, tasks = load_tasks(args.bundle)
    cases = list(dict.fromkeys(args.case or tasks))
    if set(cases) - tasks.keys():
        parser.error("Requested cases must be in the frozen bundle")
    feedback = read_json(args.feedback) if args.feedback else {}
    if not isinstance(feedback, dict) or any(
        key not in tasks or not isinstance(value, str) for key, value in feedback.items()
    ):
        raise ValueError("Feedback must map frozen cases to public feedback strings")
    manifest = {
        "transport": TRANSPORT,
        "bundle_sha256": bundle_sha256,
        "endpoint": args.endpoint,
        "model": args.model,
        "model_fingerprint": args.model_fingerprint,
        "thinking": args.thinking,
        "timeout": args.timeout,
        "sampling": {"stream": False, "max_tokens": args.max_tokens, "temperature": 0.5},
    }
    pin_manifest(args.output / "manifest.json", manifest)
    for case in cases:
        result = generate_case(
            args.output, tasks[case], manifest, args.stage, feedback.get(case, ""),
            before_dispatch=before_dispatch,
        )
        print(f"{case} stage {args.stage}: {result['status']}", flush=True)


if __name__ == "__main__":
    main()
