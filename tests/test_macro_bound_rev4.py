import hashlib
import json

import pytest

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.upstream_simd_study import prepare_case

DEFINE = "#define LEN_1D 32000"
DYNAMIC = "#define LEN_1D (32000 * (a[0] == 0))"


def _certify(original, candidate, case, build_context=None):
    return certify_fission(
        original,
        candidate,
        contract=case["correctness_contract"],
        function="s319",
        build_context=build_context,
    )


def _replay(certificate, original, candidate, build_context=None):
    return verify_certificate(
        certificate, original, candidate, build_context=build_context
    )


def _reseal(certificate):
    certificate["evidence_sha256"] = hashlib.sha256(
        json.dumps(
            {key: value for key, value in certificate.items() if key != "evidence_sha256"},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    return certificate


def _forged_positive(case, original, candidate, build_context=None):
    forged = certify_fission(
        case["original"],
        case["candidate"],
        contract=case["correctness_contract"],
        function="s319",
        build_context=build_context,
    )
    assert forged["status"] == "verified"
    forged["source_sha256"] = hashlib.sha256(original.encode()).hexdigest()
    forged["candidate_sha256"] = hashlib.sha256(candidate.encode()).hexdigest()
    return _reseal(forged)


def _negative_variants(case):
    redefined = f"{DEFINE}\n#undef LEN_1D\n{DYNAMIC}"
    second_pass = case["candidate"].replace(
        "}\nfor (int i = 0; i < LEN_1D; i++) {\n  sum += a[i];",
        "}\n#undef LEN_1D\n#define LEN_1D 31999\n"
        "for (int i = 0; i < LEN_1D; i++) {\n  sum += a[i];",
    )
    assert second_pass != case["candidate"]
    return {
        "data_dependent": (
            case["original"].replace(DEFINE, DYNAMIC),
            case["candidate"].replace(DEFINE, DYNAMIC),
        ),
        "undef_redefine": (
            case["original"].replace(DEFINE, redefined),
            case["candidate"].replace(DEFINE, redefined),
        ),
        "candidate_31999": (
            case["original"],
            case["candidate"].replace(DEFINE, "#define LEN_1D 31999"),
        ),
        "second_pass_31999": (case["original"], second_pass),
    }


@pytest.mark.parametrize("variant", sorted(_negative_variants(prepare_case())))
def test_effective_bound_negatives_and_forged_positive_fail_closed(variant):
    case = prepare_case()
    original, candidate = _negative_variants(case)[variant]
    certificate = _certify(original, candidate, case)
    replay = _replay(certificate, original, candidate)
    assert certificate["status"] == "unknown"
    assert certificate["reason"] == "effective_loop_bound_not_proven"
    assert replay["valid"]
    assert replay["status"] == "unknown"
    assert replay["replay_reason"] == "effective_loop_bound_not_proven"

    forged = _forged_positive(case, original, candidate)
    replay = _replay(forged, original, candidate)
    assert not replay["valid"]
    assert replay["status"] == "unknown"
    assert replay["replayed"] == (variant != "candidate_31999")
    assert {"semantic_replay_disagrees", "independent_fission_not_recognized"} & set(
        replay["errors"]
    )
    if variant == "candidate_31999":
        assert replay["replay_reason"] is None
    else:
        assert replay["replay_reason"] == "effective_loop_bound_not_proven"


def test_constant_and_inactive_conditional_bound_remain_verified():
    case = prepare_case()
    inactive = f"{DEFINE}\n#if 0\n#define LEN_1D 7\n#endif"
    for original, candidate in (
        (case["original"], case["candidate"]),
        (
            case["original"].replace(DEFINE, inactive),
            case["candidate"].replace(DEFINE, inactive),
        ),
    ):
        certificate = _certify(original, candidate, case)
        replay = _replay(certificate, original, candidate)
        assert certificate["status"] == "verified"
        assert replay["valid"] and replay["replayed"]
        assert replay["status"] == "verified"


@pytest.mark.parametrize("kind", ["header", "command_line"])
def test_external_bound_context_is_required_and_independently_replayed(kind):
    case = prepare_case()
    if kind == "header":
        original = case["original"].replace(DEFINE, '#include "s319_bound.h"')
        candidate = case["candidate"].replace(DEFINE, '#include "s319_bound.h"')
        context = {"headers": {"s319_bound.h": f"{DEFINE}\n"}}
    else:
        original = case["original"].replace(f"{DEFINE}\n", "")
        candidate = case["candidate"].replace(f"{DEFINE}\n", "")
        context = {"defines": {"LEN_1D": "32000"}}

    certificate = _certify(original, candidate, case, context)
    assert certificate["status"] == "verified"
    replay = _replay(certificate, original, candidate, context)
    assert replay["valid"] and replay["replayed"]
    assert replay["status"] == "verified"

    missing = _replay(certificate, original, candidate)
    assert not missing["valid"]
    assert missing["status"] == "unknown"
    assert missing["replay_reason"] == "effective_loop_bound_context_unavailable"
    assert "effective_loop_bound_context_unavailable" in missing["errors"]

    forged = _forged_positive(case, original, candidate, context)
    forged_missing = _replay(forged, original, candidate)
    assert not forged_missing["valid"]
    assert forged_missing["status"] == "unknown"
    assert forged_missing["replay_reason"] in {
        "effective_loop_bound_context_unavailable",
        "effective_loop_bound_context_mismatch",
    }

    wrong_context = {"defines": {"LEN_1D": "31999"}}
    mismatch = _replay(certificate, original, candidate, wrong_context)
    assert not mismatch["valid"]
    assert mismatch["replay_reason"] == "effective_loop_bound_context_mismatch"
