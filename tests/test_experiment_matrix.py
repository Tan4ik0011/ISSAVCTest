import json
from pathlib import Path

import pytest

from Backend.verification.experiment_matrix import (
    ARMS,
    CORPUS_VERSION,
    _independent_decision_metrics,
    _linear_percentile,
    load_corpus,
    render_markdown,
    run_matrix,
    split_corpus,
    write_matrix,
)

CORPUS = Path("eval/expression_study/corpus.json")


def test_holdout_split_is_deterministic_and_group_disjoint():
    cases = load_corpus(CORPUS)["cases"]
    first = split_corpus(cases)
    second = split_corpus(list(reversed(cases)))
    assert first["families"] == second["families"]
    assert first["family_hashes"] == second["family_hashes"]
    assert first["group_hashes"] == second["group_hashes"]
    assert first["groups"] == second["groups"]
    assert set(first["families"]["development"]).isdisjoint(
        first["families"]["holdout"],
    )
    development_ids = {case["case_id"] for case in first["development"]}
    holdout_ids = {case["case_id"] for case in first["holdout"]}
    assert development_ids.isdisjoint(holdout_ids)
    assert development_ids | holdout_ids == {case["case_id"] for case in cases}
    development_sources = {
        case[revision] for case in first["development"]
        for revision in ("original", "candidate")
    }
    holdout_sources = {
        case[revision] for case in first["holdout"]
        for revision in ("original", "candidate")
    }
    assert development_sources.isdisjoint(holdout_sources)


def test_corpus_contains_no_manual_outcome_labels():
    corpus = load_corpus(CORPUS)
    assert corpus["version"] == CORPUS_VERSION
    assert len(corpus["cases"]) == 8
    assert all(set(case) == {"case_id", "family", "original", "candidate"}
               for case in corpus["cases"])


def test_matrix_is_reproducible_and_has_no_leakage():
    first = run_matrix(CORPUS)
    second = run_matrix(CORPUS)
    assert first == second
    assert all(first["leakage_checks"].values())
    assert len(first["report_sha256"]) == 64
    assert len(first["records"]) == 8
    assert first["native"]["status"] == "disabled"
    for split in ("development", "holdout"):
        assert set(first["summary"][split]["arms"]) == set(ARMS)
        assert first["summary"][split]["cases"] > 0
        full = first["summary"][split]["arms"]["full_certificate"]
        assert full["agreement_with_certificate"] == 1.0


def test_ablation_exposes_unsafe_alias_acceptance_relative_to_certificate():
    report = run_matrix(CORPUS)
    record = next(
        item for item in report["records"] if item["case_id"] == "alias_independent"
    )
    assert record["certificate"]["status"] == "unknown"
    assert record["arms"]["order_only_baseline"] == "verified"
    assert record["arms"]["ablation_without_fp_trace"] == "verified"
    assert record["arms"]["full_certificate"] == "unknown"
    split = record["split"]
    ablation = report["summary"][split]["arms"]["ablation_without_fp_trace"]
    assert ablation["false_verified"] >= 1


def test_changed_domain_and_expression_fail_closed():
    report = run_matrix(CORPUS)
    records = {item["case_id"]: item for item in report["records"]}
    for case_id in ("changed_iteration_domain", "changed_fp_expression"):
        assert records[case_id]["certificate"]["status"] == "unknown"
        assert all(label != "verified" for label in records[case_id]["arms"].values())
    reordered = records["reordered_read_after_write"]
    assert reordered["certificate"]["status"] == "rejected"
    assert reordered["arms"]["order_only_baseline"] == "rejected"


def test_unavailable_native_evidence_is_explicit_not_synthetic(monkeypatch):
    monkeypatch.setattr(
        "Backend.verification.experiment_matrix.shutil.which", lambda _name: None,
    )
    report = run_matrix(CORPUS, native=True)
    assert report["native"] == {
        "requested": True,
        "status": "unavailable",
        "scope": "Compile-only source/LLVM/ELF evidence; no execution or speedup",
    }
    assert all(
        record["certificate"]["simd_evidence"]["status"] == "unknown"
        for record in report["records"]
    )
    assert all(record["native_error"] for record in report["records"])
    assert all("speedup" not in record for record in report["records"])


def test_report_files_contain_bound_hashes_and_limitations(tmp_path):
    report = run_matrix(CORPUS)
    json_path, markdown_path = write_matrix(report, tmp_path)
    restored = json.loads(json_path.read_text(encoding="utf-8"))
    markdown = markdown_path.read_text(encoding="utf-8")
    assert restored == report
    assert render_markdown(report) == markdown
    assert report["report_sha256"] in markdown
    assert report["implementation_sha256"] in markdown
    assert "not manual ground truth" in markdown
    assert "Native evidence: **disabled**" in markdown


def test_bootstrap_uses_interpolated_central_percentiles():
    values = [float(index) for index in range(2000)]
    assert _linear_percentile(values, 0.025) == 49.975
    assert _linear_percentile(values, 0.975) == pytest.approx(1949.025)


def test_decisive_accuracy_is_undetermined_without_decisions():
    records = [{"ground_truth": {"label": "equivalent"}}]
    metrics = _independent_decision_metrics(records, ["unknown"])
    assert metrics["decisive_coverage"] == 0.0
    assert metrics["decisive_accuracy"] is None


@pytest.mark.parametrize("fraction", [0.0, 1.0, -0.1, 1.5])
def test_invalid_holdout_fraction_is_rejected(fraction):
    cases = load_corpus(CORPUS)["cases"]
    with pytest.raises(ValueError, match="holdout_fraction"):
        split_corpus(cases, holdout_fraction=fraction)
