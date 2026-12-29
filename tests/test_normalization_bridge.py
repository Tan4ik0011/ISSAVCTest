from copy import deepcopy
from pathlib import Path

import pytest

from Backend.candidate_patch import digest
from Backend.tsvc_context import source_case
from eval.tsvc151.normalization_bridge import analyze, rebase
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


@pytest.fixture
def original():
    return (SOURCES / "s231.cpp").read_text(encoding="utf-8")


def normalized(original):
    description = describe_source(original)
    body = next(r for r in description["regions"] if r["kind"] == "BODY_INTERIOR")
    return materialize(
        original,
        description,
        {
            "region_id": body["region_id"],
            "replacement": "/* обычная форма */" + body["code"],
            "headers": [],
        },
    )


def test_existing_generator_composes_final_against_original_reference(original):
    intermediate = normalized(original)
    with pytest.raises(ValueError, match="закреплённым"):
        source_case(intermediate)
    result = analyze(original, intermediate)
    assert result["supported"]
    assert result["source_sha256"] == digest(original)
    assert result["normalized_sha256"] == digest(intermediate)
    assert result["proof"] is False
    assert result["verification_required"] is True
    description = describe_source(original)
    body = next(r for r in description["regions"] if r["kind"] == "BODY_INTERIOR")
    for proposal in result["proposals"]:
        assert proposal["original_request"]["region_id"] == body["region_id"]
        final = materialize(original, description, proposal["original_request"])
        assert final == proposal["final_source"]
        assert digest(final) == proposal["final_sha256"]
        assert proposal["lineage"]["normalized_sha256"] == digest(intermediate)
        assert proposal["lineage"]["source_sha256"] == digest(original)
        assert "обычная форма" in final
        assert "tsvc_observed_scalar" in final


@pytest.mark.parametrize("mutation", ["reference", "context", "signature", "outside_body"])
def test_reference_context_signature_and_outer_bytes_cannot_change(original, mutation):
    intermediate = normalized(original)
    if mutation == "reference":
        original += "\n"
    elif mutation == "context":
        intermediate = intermediate.replace(
            "constexpr int LEN_2D = 256", "constexpr int LEN_2D = 128"
        )
    elif mutation == "signature":
        intermediate = intermediate.replace("float s231(", "double s231(")
    else:
        intermediate += "\n// extra outside-body text\n"
    with pytest.raises(ValueError):
        analyze(original, intermediate)


def test_stale_generator_region_is_rejected(original):
    stale = next(r for r in describe_source(original)["regions"] if r["kind"] == "FOR_STMT")

    def provider(_source, _description):
        return {
            "proposals": [
                {
                    "proposal_id": "stale",
                    "request": {
                        "claim": "unchanged operator",
                        "region_id": stale["region_id"],
                        "replacement": stale["code"],
                        "headers": [],
                    },
                }
            ]
        }

    with pytest.raises(ValueError, match="region"):
        analyze(original, normalized(original), provider=provider)


def test_provider_cannot_mutate_description_binding(original):
    def provider(_source, description):
        description["source_sha256"] = "0" * 64
        return {"proposals": []}

    with pytest.raises(ValueError, match="description"):
        analyze(original, normalized(original), provider=provider)


def test_inner_patch_headers_and_utf8_compose_without_discarding_bytes(original):
    intermediate = "#include <cstdint>\n" + normalized(original)

    def provider(_source, description):
        inner = [r for r in description["regions"] if r["kind"] == "FOR_STMT"][-1]
        return {
            "proposals": [
                {
                    "proposal_id": "inner",
                    "request": {
                        "claim": "Keep exact expression; mark the inner loop",
                        "region_id": inner["region_id"],
                        "replacement": inner["code"] + " /* generated */",
                        "headers": ["cstdint", "immintrin.h"],
                    },
                }
            ]
        }

    result = analyze(original, intermediate, provider=provider)
    (proposal,) = result["proposals"]
    final = proposal["final_source"]
    assert final.count("#include <cstdint>") == 1
    assert final.count("#include <immintrin.h>") == 1
    assert "обычная форма" in final
    assert "/* generated */" in final
    assert "tsvc_observed_scalar = 0.;" in final
    assert "return 0.;" in final
    assert proposal["header_canonicalization"]["changed"] is True
    assert proposal["raw_generated_sha256"] != proposal["final_sha256"]
    assert (
        materialize(original, describe_source(original), proposal["original_request"])
        == final
    )


def test_unsupported_intermediate_reports_reason_without_claiming_equivalence(original):
    def provider(_source, _description):
        return {"proposals": [], "supported": False, "unsupported_reason": "outside family"}

    result = analyze(original, normalized(original), provider=provider)
    assert result["supported"] is False
    assert result["unsupported_reason"] == "outside family"
    assert result["proposals"] == []
    assert result["proof"] is False


def test_generator_input_remains_exact_and_ids_bind_intermediate_version(original):
    first = normalized(original)
    second = first.replace("обычная форма", "другая форма")
    seen = []

    def provider(source, description):
        seen.append((source, deepcopy(description)))
        loop = next(r for r in description["regions"] if r["kind"] == "FOR_STMT")
        return {
            "proposals": [
                {
                    "proposal_id": "same-provider-label",
                    "request": {
                        "claim": "unchanged loop",
                        "region_id": loop["region_id"],
                        "replacement": loop["code"],
                        "headers": [],
                    },
                }
            ]
        }

    one = analyze(original, first, provider=provider)
    two = analyze(original, second, provider=provider)
    assert [s for s, _ in seen] == [first, second]
    assert one["proposals"][0]["proposal_id"] != two["proposals"][0]["proposal_id"]
    assert (
        one["proposals"][0]["lineage"]["description_sha256"]
        != two["proposals"][0]["lineage"]["description_sha256"]
    )


def test_bridge_does_not_repair_model_arithmetic_or_establish_correctness(original):
    intermediate = normalized(original).replace("aa[j - 1][i]", "aa[j][i]")
    assert intermediate != normalized(original)

    def provider(_source, description):
        loop = next(r for r in description["regions"] if r["kind"] == "FOR_STMT")
        return {
            "proposals": [
                {
                    "proposal_id": "same",
                    "request": {
                        "claim": "unchanged loop",
                        "region_id": loop["region_id"],
                        "replacement": loop["code"],
                        "headers": [],
                    },
                }
            ]
        }

    result = analyze(original, intermediate, provider=provider)
    assert "aa[j - 1][i]" not in result["proposals"][0]["final_source"]
    assert result["proof"] is False
    assert result["reference"] == "original_only"


@pytest.mark.parametrize("same_source", [False, True])
def test_rebase_reproduces_exact_candidate_bytes(original, same_source):
    candidate = original if same_source else "#include <cstdint>\n" + normalized(original)
    request = rebase(original, candidate)
    assert materialize(original, describe_source(original), request) == candidate


def test_rebase_rejects_header_rewrites_instead_of_renaming_candidate(original):
    candidate = "#include <cstdint>\n#include <cstdint>\n" + normalized(original)
    with pytest.raises(ValueError, match="Exact rebase"):
        rebase(original, candidate)
