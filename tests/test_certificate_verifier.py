import copy
import hashlib
import itertools
import json
from pathlib import Path

from Backend.verification.certificate_verifier import verify_certificate
from Backend.verification.experiment_matrix import run_matrix
from Backend.verification.fission_certificate import certify_fission
from eval.expression_study.build_adversarial_corpus import build_cases
from eval.expression_study.construction_native_validation import _driver

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "eval/expression_study/adversarial_corpus.json"
SEED = "isac-adversarial-v5-frozen"


def _digest(certificate):
    payload = {key: value for key, value in certificate.items() if key != "evidence_sha256"}
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def test_independent_replay_reproduces_every_bounded_decision():
    report = run_matrix(CORPUS, holdout_fraction=0.25, seed=SEED)
    assert len(report["records"]) == 28
    assert all(record["independent_verification"]["valid"] for record in report["records"])
    replayed = [
        record
        for record in report["records"]
        if record["independent_verification"]["replayed"]
    ]
    assert len(replayed) == 10
    assert all(
        record["independent_verification"]["status"] == record["certificate"]["status"]
        for record in replayed
    )


def test_certificate_tampering_is_rejected_even_with_recomputed_hash():
    case = next(case for case in build_cases() if case["case_id"] == "zero_simple")
    report = run_matrix(CORPUS, holdout_fraction=0.25, seed=SEED)
    certificate = copy.deepcopy(
        next(
            record for record in report["records"] if record["case_id"] == case["case_id"]
        )["certificate"]
    )
    certificate["status"] = "rejected"
    certificate["evidence_sha256"] = _digest(certificate)
    replay = verify_certificate(certificate, case["original"], case["candidate"])
    assert not replay["valid"]
    assert "semantic_replay_disagrees" in replay["errors"]


def test_source_substitution_and_formal_proof_claim_are_rejected():
    report = run_matrix(CORPUS, holdout_fraction=0.25, seed=SEED)
    record = next(
        record for record in report["records"] if record["case_id"] == "zero_simple"
    )
    case = next(case for case in build_cases() if case["case_id"] == record["case_id"])
    certificate = copy.deepcopy(record["certificate"])
    certificate["evidence_sha256"] = _digest(certificate)
    replay = verify_certificate(
        certificate, case["original"].replace("0.0", "1.0"), case["candidate"]
    )
    assert not replay["valid"]
    assert "source_hash_mismatch" in replay["errors"]

    certificate = copy.deepcopy(record["certificate"])
    certificate["formal_proof"] = True
    certificate["evidence_sha256"] = _digest(certificate)
    replay = verify_certificate(certificate, case["original"], case["candidate"])
    assert not replay["valid"]
    assert "unsupported_formal_proof_claim" in replay["errors"]


def test_zero_store_lemma_exhaustive_small_states_aliases_and_permutations():
    # Model three destinations over three shared cells; all initial states and
    # alias maps are enumerated. Candidate passes can permute statements freely.
    for n in range(4):
        for initial in itertools.product((-2, 0, 5), repeat=3):
            for alias in itertools.product(range(3), repeat=3):
                original = list(initial)
                for _ in range(n):
                    for root in range(3):
                        original[alias[root]] = 0
                for permutation in itertools.permutations(range(3)):
                    candidate = list(initial)
                    for root in permutation:
                        for _ in range(n):
                            candidate[alias[root]] = 0
                    assert candidate == original


def test_alias_and_scalar_recurrence_counterexamples_are_constructive():
    # a == b: original reads the value stored in the same iteration.
    old = 5
    original_a = 1
    original_b = original_a + 2
    candidate_b = old + 2
    candidate_a = 1
    assert (original_a, original_b) == (1, 3)
    assert (candidate_a, candidate_b) == (1, 7)
    assert (original_a, original_b) != (candidate_a, candidate_b)

    # k += 1 after the store: original uses k=0,1; split reader uses k=0,0.
    original_indices = []
    k = 0
    for _ in range(2):
        original_indices.append(k)
        k += 1
    candidate_indices = [0, 0]
    assert original_indices == [0, 1]
    assert candidate_indices != original_indices


def test_construction_driver_matches_volatile_kernel_signature():
    volatile = next(
        case for case in build_cases() if case["case_id"] == "volatile_zero"
    )
    regular = next(case for case in build_cases() if case["case_id"] == "zero_simple")
    assert "kernel(volatile double*," in _driver(volatile)
    assert "kernel(volatile double*," not in _driver(regular)


def test_construction_holdout_has_all_strata_and_arms_use_independent_labels():
    report = run_matrix(CORPUS, holdout_fraction=0.25, seed=SEED)
    holdout = [record for record in report["records"] if record["split"] == "holdout"]
    assert set(report["summary"]["holdout"]["certificate_labels"]) == {
        "verified",
        "rejected",
        "unknown",
    }
    assert {record["certificate"]["status"] for record in holdout} == {
        "verified",
        "rejected",
        "unknown",
    }
    full = report["construction_evaluation"]["all"]["full_certificate"]
    syntax = report["construction_evaluation"]["all"]["syntax_only_baseline"]
    assert full["false_verified"] == full["false_rejected"] == 0
    assert syntax["false_verified"] > full["false_verified"]
    assert report["construction_evaluation"]["family_cluster_bootstrap"]["clusters"] == 28
    assert report["deduplication"]["unique_source_candidate_pairs"] == 28


def test_independent_replay_rejects_zero_store_with_memory_read_index():
    original = (
        "void kernel(double *a, double *b, int n) {\n"
        "  for (int i = 0; i < n; ++i) { a[i] = 0.0; b[*a] = 0.0; }\n"
        "}\n"
    )
    candidate = original.replace(
        "a[i] = 0.0; b[*a] = 0.0;",
        "b[*a] = 0.0; }\n  for (int i = 0; i < n; ++i) { a[i] = 0.0;",
    )
    certificate = certify_fission(original, candidate)
    assert certificate["status"] == "unknown"
    certificate["status"] = "verified"
    certificate["reason"] = "zero_store_fission_preserves_final_state"
    certificate["evidence_sha256"] = _digest(certificate)
    replay = verify_certificate(certificate, original, candidate)
    assert not replay["valid"]
    assert replay["status"] == "unknown"
    assert "semantic_replay_disagrees" in replay["errors"]


def test_independent_replay_rejects_identity_recurrence_claim():
    original = (
        "void kernel(double *a, double *b, int n) {\n"
        "  int k = 1;\n"
        "  for (int i = 0; i < n; ++i) { a[i] = k; k *= 1; }\n"
        "}\n"
    )
    candidate = original.replace(
        "a[i] = k; k *= 1;",
        "a[i] = k; }\n  for (int i = 0; i < n; ++i) { k *= 1;",
    )
    certificate = certify_fission(original, candidate)
    assert certificate["status"] == "unknown"
    certificate["status"] = "rejected"
    certificate["reason"] = "loop_carried_scalar_update_separated"
    certificate["source_schedule"]["status"] = "rejected"
    certificate["source_schedule"]["counterexample"] = {
        "kind": "loop_carried_scalar_update_separated",
        "scalar": "k",
        "reader_statement": 0,
        "update_statement": 1,
        "reader_pass": 0,
        "update_pass": 1,
    }
    certificate["evidence_sha256"] = _digest(certificate)
    replay = verify_certificate(certificate, original, candidate)
    assert not replay["valid"]
    assert replay["status"] == "unknown"
    assert "semantic_replay_disagrees" in replay["errors"]


def test_ablations_disable_rules_in_actual_certificate_reruns():
    report = run_matrix(CORPUS, holdout_fraction=0.25, seed=SEED)
    expected = {
        "ablation_without_zero_store_rule": "zero_store",
        "ablation_without_alias_counterexample": "alias_counterexample",
        "ablation_without_scalar_recurrence_rule": "scalar_recurrence",
        "ablation_without_expression_identity_evidence": "expression_identity",
    }
    for record in report["records"]:
        for arm, rule in expected.items():
            assert record["ablation_disabled_rules"][arm] == [rule]
            assert record["ablation_verification"][arm]["valid"]
    zero = next(
        record for record in report["records"] if record["case_id"] == "zero_simple"
    )
    assert zero["certificate"]["status"] == "verified"
    assert zero["arms"]["ablation_without_zero_store_rule"] == "unknown"
    restrict = next(
        record
        for record in report["records"]
        if record["case_id"] == "restrict_pointwise"
    )
    assert restrict["certificate"]["status"] == "verified"
    assert restrict["arms"]["ablation_without_expression_identity_evidence"] == "unknown"


def test_restrict_driver_excludes_alias_and_safe_index_input_is_defined():
    restrict = next(
        case for case in build_cases() if case["family"] == "restrict_pointwise"
    )
    regular = next(case for case in build_cases() if case["family"] == "zero_simple")
    indexed = next(
        case for case in build_cases() if case["family"] == "memory_read_index"
    )
    assert "alias_" not in _driver(restrict)
    assert "alias_" in _driver(regular)
    assert "p[0][i] = 1.0 + (i & 1)" in _driver(indexed)
