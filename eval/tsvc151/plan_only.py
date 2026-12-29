"""Local structured LLM planning after an authoritative TSVC request reservation."""

import json
import re
import urllib.error

from Backend.atomic_json import write_json
from Backend.candidate_patch import digest
from Backend.tsvc_context import ROOT

PLAN_FIELDS = {"family": 40, "route": 16, "change": 160, "proof": 160}
ROUTES = ("source_refactor", "direct_simd")
SAMPLING = {
    "temperature": 0.6,
    "top_p": 0.95,
    "top_k": 20,
    "min_p": 0.0,
    "presence_penalty": 0.0,
    "repeat_penalty": 1.0,
}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["plans"],
    "properties": {
        "plans": {
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": list(PLAN_FIELDS),
                "properties": {
                    key: {"type": "string", "enum": list(ROUTES)}
                    if key == "route"
                    else {"type": "string", "minLength": 1, "maxLength": limit}
                    for key, limit in PLAN_FIELDS.items()
                },
            },
        }
    },
}
SYSTEM = (
    "You plan exact C++17 AVX2 optimizations for one TSVC2 function. Return JSON with "
    "two distinct transformation plans, and no implementation. Choose a distinct "
    "structural family and concrete schedule for each, based on source and archive "
    "measurements. A plan must name a load, store, boundary or control invariant. "
    "Preserve source dependencies, bounds, FP operations and observations. No FMA, "
    "fast-math, stronger restrict or changes to the immutable harness. Use one "
    "allowed route per plan. Aim for speed on both GCC and Clang."
)


def parse_response(response):
    choice = response["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise ValueError("Planning JSON did not finish")
    document = json.loads(choice["message"]["content"])
    if not isinstance(document, dict) or set(document) != {"plans"}:
        raise ValueError("Expected a planning JSON object")
    plans = document["plans"]
    if not isinstance(plans, list) or len(plans) != 2:
        raise ValueError("Expected two plans")
    for plan in plans:
        if not isinstance(plan, dict) or set(plan) != set(PLAN_FIELDS):
            raise ValueError("Unexpected planning fields")
        for key, limit in PLAN_FIELDS.items():
            value = plan[key]
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"Invalid plan field: {key}")
            if not value.isascii() or any(ord(char) < 32 for char in value):
                raise ValueError(f"Plan field must be plain ASCII: {key}")
        if plan["route"] not in ROUTES:
            raise ValueError("Unsupported plan route")
    for key in ("family", "change"):
        identities = [tuple(re.findall(r"[a-z0-9]+", plan[key].lower())) for plan in plans]
        if not all(identities) or identities[0] == identities[1]:
            raise ValueError(f"Repeated planning field: {key}")
    return plans


def run_plan(run, row):
    """Spend the single already-charged planning slot and retain the raw reply."""
    path = run.output / "plans-json" / f"{row['case']}.json"
    if path.exists():
        raise ValueError(
            "A recorded planning call must be recovered, never dispatched again"
        )
    document = run.doc(row)
    previous = len(document["attempts"])
    budget = document["query_budget"]
    source = (ROOT / row["source"]).read_text(encoding="utf-8")
    if (
        digest(source) != row["source_sha256"]
        or run.protocol.get("planner_transport") != "plan_json_v1"
        or row["carried_requests"] != 1
        or budget["role"] != "primary"
        or budget["role_spent"] != previous + 1
        or budget["role_spent"] > budget["role_limit"]
    ):
        raise ValueError("Planning request is not charged in the registered session budget")
    payload = {
        "model": run.protocol["model_alias"],
        "stream": False,
        "max_tokens": 512,
        **SAMPLING,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "source": source,
                        "archive": row["archive_note"],
                        "source_goal": row["goals"][0]["instruction"],
                    },
                    ensure_ascii=True,
                ),
            },
        ],
        "response_format": {
            "type": "json_schema",
            "schema": SCHEMA,
            "json_schema": {"name": "tsvc_plans", "strict": True, "schema": SCHEMA},
        },
    }
    raw = None
    try:
        raw = run.model.request("/v1/chat/completions", payload)
        plans = parse_response(raw)
    except (
        urllib.error.URLError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
    ) as exc:
        result = {"status": "invalid", "reason": str(exc)}
    else:
        result = {"status": "valid", "plans": plans, "selected_index": 0}
    write_json(
        path,
        {
            "transport": "plan_json_v1",
            "protocol_sha256": run.protocol["sha256"],
            "source_sha256": row["source_sha256"],
            "session_id": document["id"],
            "budget_at_dispatch": budget,
            "attempts_before_dispatch": previous,
            "request": payload,
            "response": raw,
            "result": result,
        },
    )
    return result
