import hashlib
import json

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.upstream_simd_study import prepare_case


def test_disjoint_reduction_correct_wrong_and_unknown():
    case = prepare_case()
    certificate = certify_fission(
        case["original"], case["candidate"], contract=case["correctness_contract"]
    )
    replay = verify_certificate(certificate, case["original"], case["candidate"])
    assert certificate["status"] == "verified"
    assert certificate["reason"] == "disjoint_coupled_reduction_fission_preserves_order"
    assert replay["valid"] and replay["replayed"]
    assert replay["status"] == "verified"

    # Wrong schedule: both reductions execute before the array updates.  The
    # bounded method must abstain rather than invent an exit-state witness.
    wrong_candidate = case["candidate"].replace(
        """for (int i = 0; i < LEN_1D; i++) {
  a[i] = c[i] + d[i];
  b[i] = c[i] + e[i];
}
for (int i = 0; i < LEN_1D; i++) {
  sum += a[i];
  sum += b[i];
}""",
        """for (int i = 0; i < LEN_1D; i++) {
  sum += a[i];
  sum += b[i];
}
for (int i = 0; i < LEN_1D; i++) {
  a[i] = c[i] + d[i];
  b[i] = c[i] + e[i];
}""",
    )
    assert wrong_candidate != case["candidate"]
    wrong = certify_fission(
        case["original"], wrong_candidate, contract=case["correctness_contract"]
    )
    assert wrong["status"] == "unknown"
    assert verify_certificate(wrong, case["original"], wrong_candidate)["valid"]

    unknown = certify_fission(case["original"], case["candidate"])
    assert unknown["status"] == "unknown"
    assert verify_certificate(unknown, case["original"], case["candidate"])["valid"]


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


def test_effective_macro_bound_must_be_literal_and_identical_in_both_units():
    case = prepare_case()
    data_original = case["original"].replace(
        "#define LEN_1D 32000", "#define LEN_1D 32000 * (a[0] == 0)"
    )
    data_candidate = case["candidate"].replace(
        "#define LEN_1D 32000", "#define LEN_1D 32000 * (a[0] == 0)"
    )
    changed_candidate = case["candidate"].replace(
        "#define LEN_1D 32000", "#define LEN_1D 31999"
    )
    for original, candidate in (
        (data_original, data_candidate),
        (case["original"], changed_candidate),
    ):
        certificate = certify_fission(
            original, candidate, contract=case["correctness_contract"], function="s319"
        )
        replay = verify_certificate(certificate, original, candidate)
        assert certificate["status"] == "unknown"
        assert certificate["reason"] == "effective_loop_bound_not_proven"
        assert replay["valid"] and not replay["replayed"]
        assert replay["status"] == "unknown"

        forged = certify_fission(
            case["original"], case["candidate"], contract=case["correctness_contract"]
        )
        forged["source_sha256"] = hashlib.sha256(original.encode()).hexdigest()
        forged["candidate_sha256"] = hashlib.sha256(candidate.encode()).hexdigest()
        replay = verify_certificate(_reseal(forged), original, candidate)
        assert not replay["valid"]
        assert replay["status"] == "unknown"


def test_reduction_replay_rejects_tampered_contract():
    case = prepare_case("aligned_arrays")
    certificate = certify_fission(
        case["original"], case["candidate"], contract=case["correctness_contract"]
    )
    certificate["source_schedule"]["contract"]["arrays"] = ["a", "b", "c", "d"]
    # Recompute only the integrity envelope through the public producer by using
    # the original valid certificate hash check as a separate integrity signal.
    replay = verify_certificate(certificate, case["original"], case["candidate"])
    assert not replay["valid"]
    assert "evidence_hash_mismatch" in replay["errors"]
