"""Extended source-only matrix proposals; old provider/protocol files stay frozen."""

from __future__ import annotations

from eval.tsvc151 import (
    matrix_schedule_fill,
    matrix_schedule_induction,
    matrix_schedule_repeated,
    matrix_schedule_search,
)
from eval.tsvc151.source_patch_tools import identity


def propose(source: str, description: dict) -> dict:
    proposals, failures, seen = [], {}, set()
    for provider in (
        matrix_schedule_search,
        matrix_schedule_repeated,
        matrix_schedule_induction,
        matrix_schedule_fill,
    ):
        result = provider.propose(source, description)
        failures[provider.__name__] = result["unsupported_reason"]
        for item in result["proposals"]:
            key = identity(item["request"])
            if key not in seen:
                seen.add(key)
                proposals.append({**item, "proposal_id": key})
    return {
        "supported": bool(proposals),
        "proposals": proposals,
        "unsupported_reason": None if proposals else failures,
        "verification_required": True,
        "unchanged_source_is_an_option": True,
    }
