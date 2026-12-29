"""Source-only entry point for bounded matrix schedule proposals.

This module neither runs native code nor chooses a winning candidate. The
unchanged source remains an option; every proposal needs the existing verifier.
"""

from __future__ import annotations

from eval.tsvc151 import matrix_schedule_domains, matrix_schedule_expanded
from eval.tsvc151.source_patch_tools import identity


def propose(source: str, description: dict) -> dict:
    proposals = []
    failures = {}
    seen = set()
    for provider in (matrix_schedule_expanded, matrix_schedule_domains):
        result = provider.propose(source, description)
        failures[provider.__name__] = result["unsupported_reason"]
        for item in result["proposals"]:
            key = identity(item["request"])
            if key in seen:
                continue
            seen.add(key)
            proposals.append({**item, "proposal_id": key})
    return {
        "supported": bool(proposals),
        "proposals": proposals,
        "unsupported_reason": None if proposals else failures,
        "verification_required": True,
        "unchanged_source_is_an_option": True,
    }
