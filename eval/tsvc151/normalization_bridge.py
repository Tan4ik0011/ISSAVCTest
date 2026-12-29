"""Compose source-only generator proposals without replacing the pinned reference.

This module parses and materializes text. It never compiles or executes native
code, nor establishes that a model normalization preserves numerical behavior.
Every intermediate and final candidate must be checked against ``original`` by
the existing isolated runner before being accepted by a caller.
"""

from __future__ import annotations

import copy
import re

from Backend.candidate_patch import HEADERS, digest, validate_candidate
from Backend.tsvc_context import MARKER, source_case
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import identity, validate_request


def _canonical_headers(source):
    """Canonicalize only the separately approved include prefix before TSVC context."""
    prefix, separator, rest = source.partition(MARKER)
    if not separator:
        raise ValueError("Require immutable TSVC context")
    headers = []
    for line in prefix.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*#\s*include\s*<([^>]+)>\s*", line)
        if match is None or match[1] not in HEADERS:
            raise ValueError("Only approved headers may precede immutable context")
        headers.append(match[1])
    unique = list(dict.fromkeys(headers))
    canonical = "".join(f"#include <{header}>\n" for header in unique) + separator + rest
    return canonical, unique


def _body(description):
    bodies = [r for r in description["regions"] if r["kind"] == "BODY_INTERIOR"]
    if len(bodies) != 1:
        raise ValueError("Require exactly one complete function-body region")
    return bodies[0]


def _compose(original, original_description, candidate, minimum_n, claim):
    """Represent all final bytes using an original-bound complete-body request.

    Signature spelling, comments outside the body, helper declarations, and all
    other outside bytes must match; they are never silently dropped. The sole
    explicitly recorded canonicalization is approved include-prefix spelling and
    duplicate includes, which remains subject to final original-reference checks.
    """
    # Policy violations raise here. Returned parser diagnostics are retained for
    # the caller, not confused with compilation: the host SDK can differ from
    # the isolated GCC/Clang environment. Only the runner establishes compilation.
    diagnostics = validate_candidate(original, candidate)
    canonical, headers = _canonical_headers(candidate)
    description = describe_source(canonical)
    body = _body(description)
    target = _body(original_description)
    request = validate_request(
        {
            "region_id": target["region_id"],
            "replacement": body["code"],
            "headers": headers,
            "claim": claim,
        },
        minimum_n,
    )
    rebuilt = materialize(original, original_description, request)
    if rebuilt != canonical:
        raise ValueError("Composition would discard or change bytes outside function body")
    return request, rebuilt, diagnostics


def rebase(original: str, candidate: str, *, claim: str | None = None) -> dict:
    """Return an original-bound body request reproducing candidate bytes exactly.

    Unlike analyze's explicitly recorded generator-header canonicalization, this
    helper never changes a candidate. Noncanonical include prefixes are rejected
    because the caller will promote and identify the exact candidate it supplied.
    ``original == candidate`` is allowed; deduplication belongs to the controller.
    """
    case = source_case(original)
    if case is None:
        raise ValueError("Original reference must be an unchanged pinned TSVC source")
    request, rebuilt, _ = _compose(
        original,
        describe_source(original),
        candidate,
        case["minimum_n"],
        claim
        or "Unverified body replacement; compare this candidate with the original source.",
    )
    if rebuilt != candidate:
        raise ValueError("Exact rebase requires a canonical approved include prefix")
    return request


def analyze(original: str, normalized: str, *, provider=None) -> dict:
    """Return generator proposals composed onto the unchanged original reference.

    Only ``original`` is looked up as a pinned source. ``normalized`` remains an
    untrusted candidate, including when the generator recognizes its AST shape.
    Provider descriptions are generated here and bound to exact UTF-8 source
    bytes; a stale region or provider mutation is rejected before composition.
    """
    case = source_case(original)
    if case is None:
        raise ValueError("Original reference must be an unchanged pinned TSVC source")
    if provider is None:
        from eval.tsvc151.matrix_schedule_search_v2 import propose

        provider = propose
    original_description = describe_source(original)
    # Check that N could itself be sent to the original-reference checker without
    # discarding declarations, signature bytes or any other outside-body edits.
    _, _, normalization_diagnostics = _compose(
        original,
        original_description,
        normalized,
        case["minimum_n"],
        "Unverified normalization; compare this candidate against the original source.",
    )
    description = describe_source(normalized)
    description_sha = identity(description)
    supplied = copy.deepcopy(description)
    result = provider(normalized, supplied)
    if identity(supplied) != description_sha:
        raise ValueError("Generator mutated the source-bound description")
    if not isinstance(result, dict) or not isinstance(result.get("proposals"), list):
        raise ValueError("Malformed source-only generator result")
    lineage = {
        "source_sha256": digest(original),
        "normalized_sha256": digest(normalized),
        "description_sha256": description_sha,
    }
    proposals, seen = [], set()
    for proposal in result["proposals"]:
        if not isinstance(proposal, dict) or not isinstance(proposal.get("request"), dict):
            raise ValueError("Malformed generator proposal")
        relative = validate_request(proposal["request"], case["minimum_n"])
        # materialize resolves only IDs in our own immutable N description. O and
        # N region IDs differ even when a region's text/offsets happen to match.
        generated = materialize(normalized, description, relative)
        request, final, diagnostics = _compose(
            original,
            original_description,
            generated,
            case["minimum_n"],
            (
                "Unverified composition: model normalization followed by source-only "
                "generator transformation. Check the exact final candidate directly "
                "against the original source, not the normalized candidate."
            ),
        )
        bound = {
            **lineage,
            "generator_request_sha256": identity(relative),
            "original_request_sha256": identity(request),
            "raw_generated_sha256": digest(generated),
            "final_sha256": digest(final),
        }
        key = identity(bound)
        if key in seen:
            continue
        seen.add(key)
        proposals.append(
            {
                "proposal_id": key,
                "generator_proposal_id": proposal.get("proposal_id"),
                "generator_request": relative,
                "original_request": request,
                "final_source": final,
                "final_sha256": digest(final),
                "raw_generated_sha256": digest(generated),
                "lineage": bound,
                "metadata": copy.deepcopy(proposal.get("metadata", {})),
                "host_parser_diagnostics": diagnostics,
                "header_canonicalization": {
                    "changed": generated != final,
                    "scope": "approved include prefix only; kernel bytes unchanged",
                },
                "verification_required": True,
                "proof": False,
            }
        )
    return {
        **lineage,
        "case": case["id"],
        "reference": "original_only",
        "normalization_description": description,
        "host_parser_diagnostics": normalization_diagnostics,
        "supported": bool(proposals),
        "proposals": proposals,
        "unsupported_reason": None if proposals else result.get("unsupported_reason"),
        "verification_required": True,
        "proof": False,
    }
