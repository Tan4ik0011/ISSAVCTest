"""Validate a frozen, local study boundary before changing a primary policy."""

import hashlib
import json
import os
from pathlib import Path

from .evidence_study import implementation_hash
from .session_store import SessionConflict


def canonical_sha(value):
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def require_transition(doc, payload):
    study = os.environ.get("TSVC_STUDY_DIR")
    if not study:
        raise SessionConflict("Не задан каталог закреплённого перехода TSVC.")
    try:
        manifest = json.loads(
            (Path(study) / "launch-v43" / "transition.json").read_text(encoding="utf8")
        )
        body = {key: value for key, value in manifest.items() if key != "sha256"}
        actual = canonical_sha(body)
        entry = manifest["sessions"][doc["id"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SessionConflict(
            "Закреплённый переход сессии отсутствует или повреждён."
        ) from exc
    if actual != manifest.get("sha256") or actual != payload["transition_sha256"]:
        raise SessionConflict("SHA перехода не совпадает с закреплённым манифестом.")
    current = implementation_hash()
    if (
        current != manifest.get("implementation_sha256")
        or current != payload["implementation_sha256"]
    ):
        raise SessionConflict("Реализация не совпадает с закреплённым переходом.")
    if (
        entry.get("source_sha256") != doc["source_sha256"]
        or payload["source_sha256"] != doc["source_sha256"]
        or entry.get("expected_attempts") != payload["expected_attempts"]
        or len(doc["attempts"]) != payload["expected_attempts"]
        or entry.get("numerical_contract_sha256")
        != (doc.get("numerical_contract") or {}).get("sha256")
    ):
        raise SessionConflict(
            "Исходник, численный контракт или граница попыток изменились."
        )
    return manifest


def creation_transition(source_sha256, numerical):
    """New primary identities share the same frozen version boundary."""
    study = os.environ.get("TSVC_STUDY_DIR")
    if not study:
        return None
    try:
        manifest = json.loads(
            (Path(study) / "launch-v43" / "transition.json").read_text(encoding="utf8")
        )
        body = {key: value for key, value in manifest.items() if key != "sha256"}
        expected = canonical_sha(body)
        entry = manifest["new_sessions"][source_sha256]
        implementation = implementation_hash()
        if (
            expected != manifest["sha256"]
            or implementation != manifest["implementation_sha256"]
            or entry.get("numerical_contract_sha256") != (numerical or {}).get("sha256")
        ):
            raise ValueError("Creation boundary mismatch")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SessionConflict(
            "Новая ветвь TSVC отсутствует в закреплённом переходе."
        ) from exc
    return {
        "search_policy": "contract_family_routes_v1",
        "family_scheduler": "public_cost_ucb",
        "implementation_sha256": implementation,
        "transition_sha256": expected,
        "source_sha256": source_sha256,
        "expected_attempts": 0,
        "first_new_attempt": 1,
        "history_preserved": True,
        "model_calls": 0,
        "creation_boundary": True,
    }
