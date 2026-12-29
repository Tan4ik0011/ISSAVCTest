import json
import re
from collections import Counter
from pathlib import Path

from Backend.verification.experiment_matrix import (
    load_corpus,
    render_markdown,
    run_matrix,
    split_corpus,
)
from eval.expression_study.build_real_corpus import build_corpus

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "eval/expression_study/real_corpus.json"
V1_CORPUS = ROOT / "eval/expression_study/corpus.json"


def test_real_corpus_is_deterministic_and_serialized_from_generator():
    first = build_corpus(ROOT)
    second = build_corpus(ROOT)
    assert first == second
    assert json.loads(CORPUS.read_text(encoding="utf-8")) == first
    assert load_corpus(CORPUS) == first


def test_real_corpus_has_expected_labels_and_blinded_provenance():
    corpus = build_corpus(ROOT)
    assert len(corpus["cases"]) == 24
    assert Counter(case["ground_truth"]["label"] for case in corpus["cases"]) == {
        "equivalent": 9,
        "non_equivalent": 15,
    }
    blinded = [case for case in corpus["cases"] if case["ground_truth"]["blinded"]]
    assert len(blinded) == 16
    assert all(
        case["ground_truth"]["method"] == "source_semantics_review_before_v2_certificate"
        for case in blinded
    )
    assert all(
        case["ground_truth"]["reviewer"] == "single_agent_source_review_not_human"
        for case in corpus["cases"]
    )
    assert corpus["labeling"]["human_annotation"] is False


def test_real_corpus_preserves_v1_and_checks_all_source_paths():
    old = json.loads(V1_CORPUS.read_text(encoding="utf-8"))["cases"]
    new = build_corpus(ROOT)["cases"]
    for previous, current in zip(old, new[: len(old)], strict=True):
        assert current["case_id"] == previous["case_id"]
        assert current["family"] == previous["family"]
        assert current["original"].encode() == previous["original"].encode()
        assert current["candidate"].encode() == previous["candidate"].encode()
        assert current["ground_truth"]["blinded"] is False
    for case in new[len(old) :]:
        assert case["provenance"]["sources"]
        for source in case["provenance"]["sources"]:
            assert (ROOT / source["path"]).is_file(), source["path"]


def test_new_cases_are_single_loop_fissions_with_explicit_domain_change():
    cases = build_corpus(ROOT)["cases"][8:]
    for case in cases:
        assert len(re.findall(r"for \(int i =", case["original"])) == 1
        assert "for (int i =" not in case["candidate"]
    changed = next(
        case for case in cases if case["case_id"] == "tsvc_vpvtv_vpvpv_changed_domain"
    )
    assert changed["candidate"].count(" < n;") == 1
    assert changed["candidate"].count(" < n - 1;") == 1
    assert " < n - 1;" not in changed["original"]


def test_real_corpus_split_has_no_source_revision_leakage():
    cases = build_corpus(ROOT)["cases"]
    split = split_corpus(cases)
    development = {
        case[revision]
        for case in split["development"]
        for revision in ("original", "candidate")
    }
    holdout = {
        case[revision]
        for case in split["holdout"]
        for revision in ("original", "candidate")
    }
    assert development.isdisjoint(holdout)
    assert set(split["families"]["development"]).isdisjoint(split["families"]["holdout"])


def test_real_matrix_reports_independent_all_and_blinded_metrics():
    report = run_matrix(CORPUS)
    assert len(report["records"]) == 24
    assert all("ground_truth" in record for record in report["records"])
    assert all(report["leakage_checks"].values())
    evaluation = report["ground_truth_evaluation"]
    assert evaluation["all"]["cases"] == 24
    assert evaluation["blinded"]["cases"] == 16
    assert evaluation["all"]["labels"] == {
        "equivalent": 9,
        "non_equivalent": 15,
    }
    assert evaluation["all"]["false_verified"] == 0
    assert evaluation["blinded"]["false_verified"] == 0
    for split in ("development", "holdout"):
        assert "ground_truth_evaluation" in report["summary"][split]
    markdown = render_markdown(report)
    assert "Independent source-semantics evaluation" in markdown
    assert "single-agent review, not human annotation" in markdown
    assert "| all | 24 |" in markdown
    assert "| blinded | 16 |" in markdown
