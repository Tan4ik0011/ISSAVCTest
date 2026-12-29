"""Bounded family alternatives; previous generators remain unchanged."""

from pathlib import Path

from Backend.candidate_patch import digest
from eval.tsvc151 import (
    matrix_family_registers,
    matrix_family_tiles,
    matrix_schedule_last_row,
    matrix_schedule_packed_triangle,
    matrix_schedule_search_v3,
)
from eval.tsvc151.source_patch_tools import file_sha, identity


def helper_hashes():
    return {
        **matrix_schedule_search_v3.helper_hashes(),
        **{
            name: file_sha(Path(__file__).with_name(name))
            for name in (
                "matrix_schedule_search_v4.py",
                "matrix_family_tiles.py",
                "matrix_family_registers.py",
                "matrix_schedule_last_row.py",
                "matrix_schedule_packed_triangle.py",
            )
        },
    }


def propose(source, description):
    if description.get("source_sha256") != digest(source):
        return {
            "supported": False,
            "proposals": [],
            "unsupported_reason": "Stale description",
        }
    proposals, reasons, seen = [], {}, set()
    for provider in (
        matrix_schedule_search_v3,
        matrix_family_tiles,
        matrix_family_registers,
        matrix_schedule_last_row,
        matrix_schedule_packed_triangle,
    ):
        result = provider.propose(source, description)
        reasons[provider.__name__] = result.get("unsupported_reason")
        for item in result["proposals"]:
            key = identity(item["request"])
            if key not in seen:
                seen.add(key)
                proposals.append(
                    {**item, "proposal_id": key, "provider": provider.__name__}
                )
    return {
        "supported": bool(proposals),
        "proposals": proposals,
        "unsupported_reason": None if proposals else reasons,
        "verification_required": True,
        "unchanged_source_is_an_option": True,
    }
