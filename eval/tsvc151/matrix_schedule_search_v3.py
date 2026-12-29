"""Extend frozen matrix proposals with source-derived flat-buffer families."""

from __future__ import annotations

from pathlib import Path

from Backend.candidate_patch import digest
from eval.tsvc151 import flat_shift_simd, matrix_schedule_flat, matrix_schedule_search_v2
from eval.tsvc151.source_patch_tools import file_sha, identity

VERSION = "matrix-flat-source-v3"
PROVIDERS = (matrix_schedule_search_v2, matrix_schedule_flat, flat_shift_simd)


def helper_hashes():
    """Additional dependencies; callers also freeze the legacy provider hashes."""
    return {
        name: file_sha(Path(__file__).with_name(name))
        for name in (
            "matrix_schedule_search_v3.py",
            "matrix_schedule_flat.py",
            "flat_shift_simd.py",
        )
    }


def propose(source: str, description: dict) -> dict:
    if description.get("source_sha256") != digest(source):
        return {
            "supported": False,
            "proposals": [],
            "unsupported_reason": "Description is not bound to this source",
            "generator_version": VERSION,
            "verification_required": True,
        }
    proposals, failures, seen = [], {}, set()
    for provider in PROVIDERS:
        result = provider.propose(source, description)
        failures[provider.__name__] = result.get("unsupported_reason")
        for item in result["proposals"]:
            key = identity(item["request"])
            if key in seen:
                continue
            seen.add(key)
            proposals.append({**item, "proposal_id": key, "provider": provider.__name__})
    return {
        "supported": bool(proposals),
        "proposals": proposals,
        "unsupported_reason": None if proposals else failures,
        "generator_version": VERSION,
        "verification_required": True,
        "unchanged_source_is_an_option": True,
    }
