"""Exact byte edits of trusted, native-collected C++ expression/statement targets.

This host module does not parse or execute C++. Catalog completeness and the syntax
category of each replacement must be checked by the isolated native validator.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

MAX_EDITS = 4
MAX_PAYLOAD_CHARACTERS = 100000
MAX_REPLACEMENT_CHARACTERS = 16000
MAX_REASON_CHARACTERS = 700
PATCH_ID_PATTERN = r"[0-9a-f]{64}"
TARGET_ID_PATTERN = r"[ES][0-9a-f]{24}"
_BINDING_KEYS = ("patch_id", "candidate_sha256", "replacement_sha256")


def _utf8(value: str, label: str) -> bytes:
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{label} must contain valid UTF-8 text") from error


def _json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError) as error:
        raise ValueError("Action and catalog fields must be JSON values") from error


def _digest(value: str) -> str:
    return hashlib.sha256(_utf8(value, "Hash input")).hexdigest()


def _sha(value: Any, label: str) -> str:
    if not isinstance(value, str) or re.fullmatch(PATCH_ID_PATTERN, value) is None:
        raise ValueError(f"Use the exact saved {label} SHA-256 binding")
    return value


def catalog_binding(previous: dict[str, Any]) -> dict[str, str]:
    """Bind target identities to the saved patch, full candidate and replacement."""
    if not isinstance(previous, dict) or not isinstance(previous.get("request"), dict):
        raise ValueError("A current saved patch and request are required")
    replacement = previous["request"].get("replacement")
    if (
        not isinstance(replacement, str)
        or not replacement.strip()
        or len(replacement) > MAX_REPLACEMENT_CHARACTERS
    ):
        raise ValueError("Current replacement must contain 1..16000 characters")
    return {
        "patch_id": _sha(previous.get("patch_id"), "patch_id"),
        "candidate_sha256": _sha(previous.get("candidate_sha256"), "candidate"),
        "replacement_sha256": _digest(replacement),
    }


def make_target_id(
    binding: dict[str, str], kind: str, start_byte: int, end_byte: int, code: str
) -> str:
    """Return a short stable identity that changes with any parent binding."""
    if not isinstance(binding, dict):
        raise ValueError("Target binding is required")
    exact_binding = {key: _sha(binding.get(key), key) for key in _BINDING_KEYS}
    if kind not in ("expression", "statement"):
        raise ValueError("Target kind must be expression or statement")
    if (
        type(start_byte) is not int
        or type(end_byte) is not int
        or not 0 <= start_byte < end_byte
        or not isinstance(code, str)
        or not code.strip()
    ):
        raise ValueError("Targets require nonempty code and exact UTF-8 byte offsets")
    identity = {
        **exact_binding,
        "kind": kind,
        "start_byte": start_byte,
        "end_byte": end_byte,
        "code": code,
    }
    return ("E" if kind == "expression" else "S") + _digest(_json(identity))[:24]


def build_catalog(
    previous: dict[str, Any], targets: list[dict[str, Any]]
) -> dict[str, Any]:
    """Bind and verify exact spans supplied by the trusted native AST collector.

    Offsets are into ``request.replacement.encode('utf-8')``, excluding the full
    candidate's surrounding source. Nested targets may coexist in the catalog;
    selecting overlapping targets in one action is rejected by ``apply_edit``.
    """
    binding = catalog_binding(previous)
    original = _utf8(previous["request"]["replacement"], "Current replacement")
    if not isinstance(targets, list):
        raise ValueError("Native targets must be a complete list")
    rows = []
    seen = set()
    for target in targets:
        if not isinstance(target, dict):
            raise ValueError("Each native target must be an object")
        kind, start, end, code = (
            target.get("kind"),
            target.get("start_byte"),
            target.get("end_byte"),
            target.get("code"),
        )
        target_id = make_target_id(binding, kind, start, end, code)
        if end > len(original) or original[start:end] != _utf8(code, "Target code"):
            raise ValueError("Target code must equal its exact current UTF-8 byte span")
        if target.get("target_id", target_id) != target_id:
            raise ValueError("Target ID differs from its exact current binding")
        if target_id in seen:
            raise ValueError("Duplicate target in native catalog")
        seen.add(target_id)
        row = copy.deepcopy(target)
        row["target_id"] = target_id
        rows.append(row)
    rows.sort(key=lambda row: (row["start_byte"], row["end_byte"], row["kind"]))
    return {**binding, "targets": rows}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Duplicate JSON field: {key}")
        value[key] = item
    return value


def _reject_constant(value: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {value}")


def _validate_action(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Return one complete JSON action object")
    if len(_json(value)) > MAX_PAYLOAD_CHARACTERS:
        raise ValueError("Action exceeds the bounded 100000-character payload limit")
    kind = value.get("action")
    if kind == "revise":
        if set(value) != {"action", "patch_id", "edits", "reason"}:
            raise ValueError("revise requires exactly action, patch_id, edits and reason")
        patch_id = value["patch_id"]
        if patch_id != "current":
            _sha(patch_id, "patch_id")
        edits = value["edits"]
        if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
            raise ValueError("Use one to four complete target edits")
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) != {"target_id", "code"}:
                raise ValueError("Each edit requires exactly target_id and code")
            if (
                not isinstance(edit["target_id"], str)
                or re.fullmatch(TARGET_ID_PATTERN, edit["target_id"]) is None
            ):
                raise ValueError("Use a supplied current target_id")
            if not isinstance(edit["code"], str) or not edit["code"].strip():
                raise ValueError("Use the nonempty complete replacement node code")
            _utf8(edit["code"], "Edit code")
    elif kind == "finish":
        if set(value) != {"action", "reason"}:
            raise ValueError("finish requires exactly action and reason")
    else:
        raise ValueError("Use revise or finish")
    reason = value["reason"]
    if (
        not isinstance(reason, str)
        or not reason.strip()
        or len(reason) > MAX_REASON_CHARACTERS
    ):
        raise ValueError("State a short nonempty reason in at most 700 characters")
    _utf8(reason, "Reason")
    return value


def parse_action(text: str, *, finish_reason: str | None = None) -> dict[str, Any]:
    """Parse the whole response without extraction, fallback, cropping or repairs."""
    if finish_reason not in (None, "stop"):
        raise ValueError("Reject incomplete response finish_reason; no truncated repairs")
    if not isinstance(text, str) or len(text) > MAX_PAYLOAD_CHARACTERS:
        raise ValueError("Return one bounded JSON action within 100000 characters")
    _utf8(text, "Action payload")
    try:
        value = json.loads(
            text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError(
            "Return one complete JSON action; partial responses are rejected"
        ) from error
    return _validate_action(value)


def action_schema(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """Describe the narrow wire protocol, optionally restricting current target IDs."""
    target_schema: dict[str, Any] = {
        "type": "string",
        "pattern": "^" + TARGET_ID_PATTERN + "$",
    }
    if catalog is not None:
        if not isinstance(catalog, dict) or not isinstance(catalog.get("targets"), list):
            raise ValueError("Use the current target catalog for the response schema")
        if any(not isinstance(target, dict) for target in catalog["targets"]):
            raise ValueError("Response schema requires bound current target objects")
        target_ids = [target.get("target_id") for target in catalog["targets"]]
        if any(
            not isinstance(target_id, str)
            or re.fullmatch(TARGET_ID_PATTERN, target_id) is None
            for target_id in target_ids
        ):
            raise ValueError("Response schema requires bound current target IDs")
        target_schema = {"type": "string", "enum": target_ids}
    reason = {"type": "string", "minLength": 1, "maxLength": MAX_REASON_CHARACTERS}
    revise = {
        "type": "object",
        "properties": {
            "action": {"const": "revise"},
            "patch_id": {
                "type": "string",
                "pattern": "^(current|" + PATCH_ID_PATTERN + ")$",
            },
            "edits": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_EDITS,
                "items": {
                    "type": "object",
                    "properties": {
                        "target_id": target_schema,
                        "code": {"type": "string", "minLength": 1},
                    },
                    "required": ["target_id", "code"],
                    "additionalProperties": False,
                },
            },
            "reason": reason,
        },
        "required": ["action", "patch_id", "edits", "reason"],
        "additionalProperties": False,
    }
    finish = {
        "type": "object",
        "properties": {"action": {"const": "finish"}, "reason": reason},
        "required": ["action", "reason"],
        "additionalProperties": False,
    }
    branches = [revise, finish] if catalog is None or catalog["targets"] else [finish]
    return {"type": "object", "oneOf": branches}


def response_format(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """Use the pinned local server's existing JSON-object schema envelope."""
    return {"type": "json_object", "schema": action_schema(catalog)}


def apply_edit(
    previous: dict[str, Any], catalog: dict[str, Any], action: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply selected nonoverlapping original byte spans with exact model code.

    The returned request still requires isolated native category validation and
    the existing compilation/correctness gates. Headers, inputs and claim are
    copied unchanged; this function makes no mathematical or syntax repairs.
    """
    _validate_action(action)
    if action["action"] != "revise":
        raise ValueError("Only revise can apply a target edit")
    binding = catalog_binding(previous)
    if not isinstance(catalog, dict) or any(
        catalog.get(key) != binding[key] for key in _BINDING_KEYS
    ):
        raise ValueError("Target catalog binding is stale for the current saved patch")
    trusted = build_catalog(previous, catalog.get("targets"))
    if action["patch_id"] not in ("current", binding["patch_id"]):
        raise ValueError("Revise the exact current patch_id")
    targets = {target["target_id"]: target for target in trusted["targets"]}
    spans = []
    for edit in action["edits"]:
        target = targets.get(edit["target_id"])
        if target is None:
            raise ValueError("Unknown or stale target_id for the current saved patch")
        if edit["code"] == target["code"]:
            raise ValueError(
                "Each edit must change its target; unchanged edits are rejected"
            )
        spans.append(
            {
                "target_id": target["target_id"],
                "kind": target["kind"],
                "start_byte": target["start_byte"],
                "end_byte": target["end_byte"],
                "old_code": target["code"],
                "code": edit["code"],
            }
        )
    spans.sort(key=lambda row: (row["start_byte"], row["end_byte"]))
    if any(a["end_byte"] > b["start_byte"] for a, b in zip(spans, spans[1:], strict=False)):
        raise ValueError("Selected targets overlap or duplicate another edit")
    original = _utf8(previous["request"]["replacement"], "Current replacement")
    chunks = []
    cursor = 0
    for span in spans:
        chunks.extend(
            [original[cursor : span["start_byte"]], _utf8(span["code"], "Edit code")]
        )
        cursor = span["end_byte"]
    chunks.append(original[cursor:])
    changed = b"".join(chunks).decode("utf-8")
    if not changed.strip() or len(changed) > MAX_REPLACEMENT_CHARACTERS:
        raise ValueError("Edited replacement exceeds the 16000-character limit or is empty")
    if changed == previous["request"]["replacement"]:
        raise ValueError("Revision must change the replacement")
    request = copy.deepcopy(previous["request"])
    request["replacement"] = changed
    revision = {
        "parent_patch_id": binding["patch_id"],
        "parent_candidate_sha256": binding["candidate_sha256"],
        "parent_replacement_sha256": binding["replacement_sha256"],
        "replacement_sha256": _digest(changed),
        "reason": action["reason"],
        "edits": spans,
        "old_bytes": sum(span["end_byte"] - span["start_byte"] for span in spans),
        "new_bytes": sum(len(_utf8(span["code"], "Edit code")) for span in spans),
        "code_changed": True,
        "region_unchanged": True,
        "headers_unchanged": True,
        "inputs_unchanged": True,
    }
    return request, revision
