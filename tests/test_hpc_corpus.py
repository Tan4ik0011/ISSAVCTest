import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from Backend.verification.experiment_matrix import (
    HPC_CORPUS_VERSION,
    load_corpus,
    run_matrix,
    split_corpus,
)
from eval.expression_study.build_hpc_corpus import (
    build_corpus,
    materialize_native_source,
)
from eval.expression_study.hpc_native_validation import (
    _driver,
    run_hpc_differential_case,
    run_hpc_native_validation,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "eval/expression_study/hpc_corpus.json"
EXPECTED_GROUPS = {
    "lulesh_calc_elem_node_normals_pfx_then_pfy_pfz": [[0], [1, 2]],
    "lulesh_calc_elem_node_normals_pfx_pfy_then_pfz": [[0, 1], [2]],
    "minife_fused_waxpby_split_reversed": [[1], [0]],
    "hecbench_cross_kernel_output_fission": [[3, 6], [4, 7], [5, 8]],
    "hecbench_cross2_kernel_output_fission": [[9, 12], [10, 13], [11, 14]],
    "hecbench_cross3_kernel_output_fission": [[9, 12], [10, 13], [11, 14]],
    "hecbench_resize_inner_index_fission": [[0], [1], [2]],
}


def test_hpc_corpus_is_deterministic_and_serialized_from_generator():
    first = build_corpus(ROOT)
    second = build_corpus(ROOT)
    assert first == second
    assert json.loads(CORPUS.read_text(encoding="utf-8")) == first
    assert load_corpus(CORPUS) == first
    assert first["version"] == HPC_CORPUS_VERSION
    assert len(first["cases"]) == 7


def test_every_original_is_a_unique_byte_exact_commit_pinned_extraction():
    corpus = build_corpus(ROOT)
    manifest = json.loads(
        (ROOT / "eval/hpc_corpus/sources/manifest.json").read_text(encoding="utf-8")
    )
    manifest_by_path = {
        "eval/hpc_corpus/sources/" + item["path"]: item for item in manifest["files"]
    }
    for case in corpus["cases"]:
        provenance = case["provenance"]
        assert re.fullmatch(r"[0-9a-f]{40}", provenance["commit"])
        for source in provenance["sources"]:
            payload = (ROOT / source["path"]).read_bytes()
            assert hashlib.sha256(payload).hexdigest() == source["sha256"]
            assert len(payload) == source["bytes"]
            assert source["commit"] == provenance["commit"]
            assert provenance["commit"] in source["raw_url"]
            assert source["path"] in manifest_by_path
            extracted = payload[source["start_byte"] : source["end_byte"]]
            assert extracted.decode("utf-8") in {
                case["original"], provenance.get("compile_helpers")
            }
            assert payload.count(extracted) == 1
            assert hashlib.sha256(extracted).hexdigest() == source["extraction_sha256"]
            assert source["start_line"] >= 1
            assert source["end_line"] >= source["start_line"]
        primary = provenance["sources"][0]
        original = (ROOT / primary["path"]).read_bytes()[
            primary["start_byte"] : primary["end_byte"]
        ]
        assert original == case["original"].encode("utf-8")
        license_path = ROOT / primary["license_path"]
        assert license_path.is_file()
        expected_license_hash = primary.get("license_sha256", primary["sha256"])
        actual_license_hash = hashlib.sha256(license_path.read_bytes()).hexdigest()
        assert actual_license_hash == expected_license_hash


def test_projects_functions_and_file_specific_licenses_are_fixed():
    corpus = build_corpus(ROOT)
    projects = {
        case["provenance"]["sources"][0]["project"] for case in corpus["cases"]
    }
    assert projects == {"LULESH", "miniFE", "HeCBench"}
    functions = {
        case["provenance"]["sources"][0]["function"] for case in corpus["cases"]
    }
    assert functions == {
        "CalcElemNodeNormals",
        "fused_waxpby",
        "cross_kernel",
        "cross2_kernel",
        "cross3_kernel",
        "resize",
    }
    resize = next(case for case in corpus["cases"] if "resize" in case["case_id"])
    cross = next(case for case in corpus["cases"] if "cross_kernel" in case["case_id"])
    assert resize["provenance"]["license"].startswith("Apache-2.0")
    assert cross["provenance"]["license"].startswith("BSD-3-Clause")
    assert "LGPL-2.1-or-later" in corpus["cases"][2]["provenance"]["license"]


def test_labels_were_authored_before_v3_and_cover_safe_and_unsafe_semantics():
    corpus = build_corpus(ROOT)
    assert Counter(case["ground_truth"]["label"] for case in corpus["cases"]) == {
        "equivalent": 2,
        "non_equivalent": 5,
    }
    assert corpus["labeling"] == {
        "reviewers": 1,
        "human_annotation": False,
        "new_cases": "All labels authored before running the v3 certificate/native matrix.",
        "blinded_cases": 7,
    }
    for case in corpus["cases"]:
        truth = case["ground_truth"]
        assert truth["blinded"] is True
        assert truth["method"] == "source_semantics_review_before_v3_certificate"
        assert truth["reviewer"] == "single_agent_source_review_not_human"
        assert truth["rationale"]
    minife = corpus["cases"][2]
    assert "alias" in minife["ground_truth"]["rationale"].lower()
    assert minife["provenance"]["alias_profiles"] == [[2, 3], [2, 4]]


def test_candidates_change_only_the_declared_mechanical_fission():
    for case in build_corpus(ROOT)["cases"]:
        transformation = case["provenance"]["transformation"]
        assert transformation["kind"] == "mechanical_loop_fission"
        assert transformation["groups"] == EXPECTED_GROUPS[case["case_id"]]
        assert transformation["candidate_loop_count"] == len(transformation["groups"])
        assert transformation["fp_expressions_changed"] is False
        assert transformation["iteration_domains_changed"] is False
        assert transformation["restrict_added"] is False
        original_signature = case["original"].partition("{")[0]
        candidate_signature = case["candidate"].partition("{")[0]
        assert candidate_signature == original_signature
        assert case["candidate"] != case["original"]
        assert case["original"].count(transformation["loop_header"]) == 1
        assert case["candidate"].count(transformation["loop_header"]) == len(
            transformation["groups"]
        )
        native_original = materialize_native_source(case, "original")
        native_candidate = materialize_native_source(case, "candidate")
        assert case["original"] in native_original
        assert case["candidate"] in native_candidate
        assert case["provenance"]["native_adapter"] in native_original
        assert case["provenance"]["native_adapter"] in native_candidate
        assert case["provenance"]["analysis_function"] == case["provenance"][
            "sources"
        ][0]["function"]


def test_hpc_split_has_no_family_or_source_revision_leakage():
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
    # Both LULESH fission choices share one original and must stay in one partition.
    lulesh_partitions = {
        case["case_id"]
        for case in split["development"] + split["holdout"]
        if case["case_id"].startswith("lulesh_")
    }
    assert len(lulesh_partitions) == 2
    report = run_matrix(CORPUS)
    assert all(report["leakage_checks"].values())
    assert report["ground_truth_evaluation"]["all"]["false_verified"] == 0
    assert report["ground_truth_evaluation"]["blinded"]["false_verified"] == 0
    # v3 deliberately declines the old broad verdicts: these loops do not satisfy
    # the strengthened zero-store, visible-alias or scalar-counterexample premises.
    assert report["ground_truth_evaluation"]["all"]["certificate_outcomes"] == {
        "unknown": 7,
    }
    assert report["ground_truth_evaluation"]["all"]["end_to_end_accuracy"] == 0.0
    assert report["ground_truth_evaluation"]["blinded"]["end_to_end_accuracy"] == 0.0
    for record in report["records"]:
        certificate = record["certificate"]
        schedule = certificate.get("source_schedule")
        if schedule is None:
            assert certificate["status"] == "unknown"
        else:
            assert schedule["recognized"] is True
            assert certificate["status"] == schedule["status"]


def test_native_driver_binds_sizes_aliases_and_does_not_pollute_std_min():
    corpus = build_corpus(ROOT)
    for case in corpus["cases"]:
        driver = _driver(case)
        assert "@MULTIPLIER@" not in driver
        assert "@MINIMUM@" not in driver
        assert "@ALIASES@" not in driver
        for index, _profile in enumerate(case["provenance"]["alias_profiles"]):
            assert f"alias_{index}_8" in driver
            assert f"alias_{index}_32" in driver
    resize = corpus["cases"][-1]
    assert "resize<double, 4>" in materialize_native_source(resize, "original")
    assert "static_cast<size_t>(n)" in resize["provenance"]["native_adapter"]


def test_hpc_native_report_scores_certificate_and_differential_independently(monkeypatch):
    corpus = build_corpus(ROOT)
    matrix = {
        "corpus_sha256": "a" * 64,
        "report_sha256": "b" * 64,
        "records": [
            {
                "case_id": case["case_id"],
                "certificate": {
                    "status": "unknown",
                    "simd_evidence": {"status": "unknown", "transitions": {}},
                },
            }
            for case in corpus["cases"]
        ],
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

    def fake_differential(case):
        equivalent = case["ground_truth"]["label"] == "equivalent"
        return {
            "case_id": case["case_id"],
            "ground_truth": case["ground_truth"],
            "status": "verified" if equivalent else "mismatch",
            "executions": [],
        }

    monkeypatch.setattr(
        "eval.expression_study.hpc_native_validation._version", lambda command: command
    )
    report, restored = run_hpc_native_validation(
        CORPUS,
        matrix_runner=lambda _path, **_kwargs: matrix,
        mutation_runner=lambda *_args, **_kwargs: mutation,
        differential_runner=fake_differential,
    )
    assert restored is matrix
    assert report["summary"]["differential_statuses"] == {
        "verified": 2,
        "mismatch": 5,
    }
    assert report["summary"]["infrastructure_errors"] == 0
    for scope in ("all", "blinded"):
        methods = report["ground_truth_evaluation"][scope]
        assert methods["certificate"]["false_verified"] == 0
        assert methods["differential"]["false_verified"] == 0
        assert methods["differential"]["end_to_end_accuracy"] == 1.0
    assert len(report["report_sha256"]) == 64


def test_saved_v3_reports_match_current_sources_and_native_results():
    corpus = build_corpus(ROOT)
    results = ROOT / "eval/expression_study/results_hpc"
    matrix = json.loads((results / "matrix.json").read_text(encoding="utf-8"))
    native = json.loads((results / "native.json").read_text(encoding="utf-8"))

    for report in (matrix, native):
        stored_hash = report["report_sha256"]
        payload = {key: value for key, value in report.items() if key != "report_sha256"}
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        assert hashlib.sha256(canonical.encode()).hexdigest() == stored_hash
    assert native["matrix_report_sha256"] == matrix["report_sha256"]
    assert native["corpus_sha256"] == matrix["corpus_sha256"]
    assert matrix["native"]["status"] == "available"
    assert all(not record["native_error"] for record in matrix["records"])

    matrix_records = {record["case_id"]: record for record in matrix["records"]}
    native_records = {record["case_id"]: record for record in native["differential"]}
    assert set(matrix_records) == set(native_records) == set(EXPECTED_GROUPS)
    for case in corpus["cases"]:
        case_id = case["case_id"]
        matrix_record = matrix_records[case_id]
        native_record = native_records[case_id]
        expected_status = (
            "verified"
            if case["ground_truth"]["label"] == "equivalent"
            else "mismatch"
        )
        expected_certificate = (
            "verified"
            if case["ground_truth"]["label"] == "equivalent"
            else "rejected"
        )
        assert native_record["status"] == expected_status
        assert native_record["certificate_status"] == expected_certificate
        assert native_record["simd_evidence_status"] == "not_applicable"
        assert matrix_record["certificate"]["status"] == expected_certificate
        assert matrix_record["certificate"]["source_schedule"]["recognized"] is True
        assert native_record["ground_truth"] == case["ground_truth"]
        assert native_record["adapter_sha256"] == hashlib.sha256(
            case["provenance"]["native_adapter"].encode()
        ).hexdigest()
        for revision in ("original", "candidate"):
            source = materialize_native_source(case, revision)
            assert native_record["native_source_sha256"][revision] == hashlib.sha256(
                source.encode()
            ).hexdigest()
            assert matrix_record[f"{revision}_sha256"] == hashlib.sha256(
                case[revision].encode()
            ).hexdigest()
        assert len(native_record["executions"]) == 4
        assert {
            execution["config"] for execution in native_record["executions"]
        } == {"Clang -O3 exact-FP", "GCC -O3 exact-FP", "ASan", "UBSan"}
        assert all(
            execution["executed_cases"] == native_record["boundary_case_count"]
            for execution in native_record["executions"]
        )

    assert native["summary"]["infrastructure_errors"] == 0
    assert native["summary"]["differential_statuses"] == {
        "verified": 2,
        "mismatch": 5,
    }
    assert native["summary"]["matrix_simd_transitions"] == {}
    assert native["summary"]["resolved_fixed_simd_expressions"] == 2
    assert native["summary"]["confirmed_simd_loss_mutations"] == 2
    for scope in ("all", "blinded"):
        methods = native["ground_truth_evaluation"][scope]
        assert methods["certificate"]["outcomes"] == {
            "verified": 2,
            "rejected": 5,
        }
        assert methods["certificate"]["false_verified"] == 0
        assert methods["certificate"]["false_rejected"] == 0
        assert methods["certificate"]["end_to_end_accuracy"] == 1.0
        assert methods["differential"]["false_verified"] == 0
        assert methods["differential"]["false_rejected"] == 0
        assert methods["differential"]["end_to_end_accuracy"] == 1.0


@pytest.mark.skipif(
    not Path("/.dockerenv").is_file(), reason="requires isolated native container"
)
def test_native_lulesh_and_alias_counterexample_smoke():
    corpus = build_corpus(ROOT)
    lulesh = run_hpc_differential_case(corpus["cases"][0])
    minife = run_hpc_differential_case(corpus["cases"][2])
    assert lulesh["status"] == "verified"
    assert minife["status"] == "mismatch"
    assert len(lulesh["executions"]) == 4
    assert all(item["valid"] for item in lulesh["executions"])
    assert all(item["mismatches"] == 4 for item in minife["executions"])
