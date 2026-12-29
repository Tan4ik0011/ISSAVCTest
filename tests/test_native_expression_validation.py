import json
from pathlib import Path

from eval.expression_study import native_validation
from eval.expression_study.native_validation import (
    OPTIMIZED_FLAGS,
    configure_exact_fp_engine,
    render_markdown,
    run_differential_case,
    run_native_validation,
)

CORPUS = Path("eval/expression_study/corpus.json")
REAL_CORPUS = Path("eval/expression_study/real_corpus.json")


class FakeEngine:
    def __init__(self, result):
        self.result = result

    def run(self, original, candidate, *, benchmark_size, measure_performance):
        assert original != candidate
        assert benchmark_size == 1024
        assert measure_performance is False
        return self.result


def successful_result():
    return {
        "success": True,
        "validation_passed": True,
        "failure_stage": "benchmark",
        "boundary_cases": [["0"], ["32"]],
        "sanitizers": [
            {
                "config": "ASan",
                "valid": True,
                "mismatches": 0,
                "speedup": None,
                "cases": [{"case_id": "size_0", "valid": True}],
            }
        ],
        "results": [
            {
                "config": "Clang -O3 exact-FP",
                "valid": True,
                "mismatches": 0,
                "speedup": 100.0,
                "cases": [{"case_id": "size_0", "valid": True}],
            }
        ],
    }


def test_engine_preserves_exact_fp_and_does_not_enable_fast_math():
    engine = configure_exact_fp_engine()
    assert {config.name for config in engine.configs} == {
        "GCC -O3 exact-FP",
        "Clang -O3 exact-FP",
    }
    for config in engine.configs:
        assert config.flags == OPTIMIZED_FLAGS
        assert "-ffp-contract=off" in config.flags
        assert "-ffast-math" not in config.flags
    for _name, flags in engine.sanitizer_flags:
        assert "-ffp-contract=off" in flags
        assert "-ffast-math" not in flags


def test_differential_summary_discards_timings_and_speedup():
    record = run_differential_case(
        {"case_id": "case", "family": "family", "original": "a", "candidate": "b"},
        FakeEngine(successful_result()),
    )
    assert record["status"] == "verified"
    assert record["boundary_case_count"] == 2
    assert record["executions"][1]["config"] == "Clang -O3 exact-FP"
    assert "speedup" not in json.dumps(record)
    assert "original_time" not in json.dumps(record)


def test_early_mismatch_retains_executed_boundary_count():
    result = successful_result()
    result["validation_passed"] = False
    result.pop("boundary_cases")
    result["results"] = []
    result["sanitizers"][0]["valid"] = False
    result["sanitizers"][0]["mismatches"] = 1
    result["sanitizers"][0]["cases"] = [
        {"case_id": f"case_{index}", "valid": index != 3} for index in range(19)
    ]
    record = run_differential_case(
        {"case_id": "case", "family": "family", "original": "a", "candidate": "b"},
        FakeEngine(result),
    )
    assert record["status"] == "mismatch"
    assert record["boundary_case_count"] == 19
    assert record["executions"][0]["failed_case_ids"] == ["case_3"]


def test_native_report_binds_certificate_and_simd_results(monkeypatch):
    corpus = native_validation.load_corpus(CORPUS)
    records = [
        {
            "case_id": case["case_id"],
            "certificate": {
                "status": "unknown",
                "simd_evidence": {"status": "unknown", "transitions": {}},
            },
        }
        for case in corpus["cases"]
    ]
    matrix = {
        "corpus_sha256": "a" * 64,
        "report_sha256": "b" * 64,
        "records": records,
    }
    mutation = {
        "baseline": {"attributions": [{"status": "resolved", "vectorized": True}]},
        "summary": {
            "generated": 1,
            "confirmed": 1,
            "partial": 0,
            "not_confirmed": 0,
            "unknown": 0,
            "lost_expressions": 1,
        },
    }
    monkeypatch.setattr(native_validation, "_version", lambda command: command)
    report, restored_matrix = run_native_validation(
        CORPUS,
        engine_factory=lambda: FakeEngine(successful_result()),
        matrix_runner=lambda _path, **_kwargs: matrix,
        mutation_runner=lambda *_args, **_kwargs: mutation,
    )
    assert restored_matrix is matrix
    assert report["summary"]["cases"] == 8
    assert report["summary"]["differential_statuses"] == {"verified": 8}
    assert report["summary"]["resolved_fixed_simd_expressions"] == 1
    assert report["summary"]["confirmed_simd_loss_mutations"] == 1
    assert len(report["report_sha256"]) == 64
    assert "ground_truth_evaluation" not in report
    assert "no performance claim" in render_markdown(report)
    assert "speedup" not in json.dumps(report["differential"])


def test_native_report_scores_labels_independently_for_v2(tmp_path, monkeypatch):
    real = native_validation.load_corpus(REAL_CORPUS)
    equivalent = next(
        case
        for case in real["cases"]
        if case["ground_truth"]["blinded"] and case["ground_truth"]["label"] == "equivalent"
    )
    non_equivalent = next(
        case
        for case in real["cases"]
        if case["ground_truth"]["blinded"]
        and case["ground_truth"]["label"] == "non_equivalent"
    )
    cases = [equivalent, non_equivalent]
    corpus_path = tmp_path / "labeled.json"
    corpus_path.write_text(
        json.dumps({**real, "cases": cases}),
        encoding="utf-8",
    )
    labels = {case["original"]: case["ground_truth"]["label"] for case in cases}

    class LabelAwareEngine:
        def run(self, original, candidate, *, benchmark_size, measure_performance):
            assert original != candidate
            assert benchmark_size == 1024
            assert measure_performance is False
            result = successful_result()
            if labels[original] == "non_equivalent":
                result["validation_passed"] = False
            return result

    records = [
        {
            "case_id": case["case_id"],
            "certificate": {
                "status": (
                    "verified"
                    if case["ground_truth"]["label"] == "equivalent"
                    else "rejected"
                ),
                "simd_evidence": {"status": "unknown", "transitions": {}},
            },
        }
        for case in cases
    ]
    matrix = {
        "corpus_sha256": "a" * 64,
        "report_sha256": "b" * 64,
        "records": records,
    }
    mutation = {
        "baseline": {"attributions": []},
        "summary": {
            "generated": 0,
            "confirmed": 0,
            "partial": 0,
            "not_confirmed": 0,
            "unknown": 0,
            "lost_expressions": 0,
        },
    }
    monkeypatch.setattr(native_validation, "_version", lambda command: command)
    report, _ = run_native_validation(
        corpus_path,
        engine_factory=LabelAwareEngine,
        matrix_runner=lambda _path, **_kwargs: matrix,
        mutation_runner=lambda *_args, **_kwargs: mutation,
    )
    assert all("ground_truth" in record for record in report["differential"])
    for scope in ("all", "blinded"):
        evaluation = report["ground_truth_evaluation"][scope]
        for method in ("certificate", "differential"):
            metrics = evaluation[method]
            assert metrics["cases"] == 2
            assert metrics["false_verified"] == 0
            assert metrics["false_rejected"] == 0
            assert metrics["missed_verified"] == 0
            assert metrics["end_to_end_accuracy"] == 1.0
    assert report["summary"]["certificate_verified_differential_mismatch"] == 0
    assert "Independent source-semantics evaluation" in render_markdown(report)
