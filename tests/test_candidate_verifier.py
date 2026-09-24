from __future__ import annotations

from Backend.benchmark_queue import BenchmarkQueueError
from Backend.candidate_verifier import CandidateVerifier
from Backend.vector_verification_matrix import FloatingPointPolicy
from Backend.vectorization_ir import MemoryVectorPlan


class _Client:
    def __init__(self, result=None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls = 0

    def run(self, original, candidate):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


class _MatrixClient:
    def __init__(self, result):
        self.result = result
        self.matrix = None

    def run(self, original, candidate, *, verification_matrix=None):
        self.matrix = verification_matrix
        return self.result


def _plan(family: str = "elementwise") -> MemoryVectorPlan:
    return MemoryVectorPlan(
        strategy_id=f"trusted.test.{family}",
        level=4,
        family=family,
        backend="portable_simd",
        accesses=(),
        scalar_fallback=True,
        remainder="scalar_epilogue",
        reduction_operator="+" if family == "reduction" else None,
        vector_width=4,
    )


def test_verified_report_keeps_real_benchmark_data() -> None:
    payload = {
        "success": True,
        "validation_passed": True,
        "results": [{"valid": True, "speedup": 1.25}],
        "sanitizers": [{"config": "g++ ASan", "valid": True}],
    }
    report = CandidateVerifier(_Client(payload)).verify("old", "new")

    assert report.status == "verified"
    assert report.stage == "benchmark"
    assert report.benchmark_result is payload


def test_candidate_parse_failure_maps_to_compile_failed() -> None:
    report = CandidateVerifier(_Client({
        "success": False,
        "failure_stage": "parse_candidate",
        "error": "line 4: expected expression",
    })).verify("old", "new")

    assert report.status == "compile_failed"
    assert report.stage == "parse_candidate"


def test_sanitizer_runtime_failure_maps_to_unsafe() -> None:
    report = CandidateVerifier(_Client({
        "success": False,
        "failure_stage": "sanitizer",
        "error": "AddressSanitizer: heap-buffer-overflow",
    })).verify("old", "new")

    assert report.status == "unsafe"
    assert report.stage == "sanitizer"


def test_boundary_mismatch_is_explicit() -> None:
    result = {
        "success": True,
        "validation_passed": False,
        "failure_stage": "sanitizer_correctness",
        "results": [],
    }
    report = CandidateVerifier(_Client(result)).verify("old", "new")

    assert report.status == "mismatch"
    assert report.stage == "sanitizer_correctness"


def test_missing_runner_is_unsupported() -> None:
    report = CandidateVerifier(None).verify("old", "new")
    assert report.status == "unsupported"
    assert report.stage == "queue"


def test_runner_timeout_is_explicit() -> None:
    report = CandidateVerifier(_Client(
        error=BenchmarkQueueError("Benchmark runner did not respond within 5 seconds")
    )).verify("old", "new")
    assert report.status == "timeout"
    assert report.stage == "queue"


def test_alias_guard_requires_fast_and_fallback_coverage() -> None:
    report = CandidateVerifier(_Client({
        "success": True,
        "validation_passed": False,
        "failure_stage": "alias_guard",
        "alias_guard": {
            "required": True,
            "range_proof": True,
            "fast_path_verified": True,
            "fallback_path_verified": False,
        },
    })).verify("old", "new")

    assert report.status == "unsafe"
    assert report.stage == "alias_guard"


def test_plan_selects_matrix_and_requires_complete_coverage() -> None:
    client = _MatrixClient({
        "success": True,
        "validation_passed": True,
        "verification_matrix": {
            "required": True,
            "verified": True,
            "required_case_ids": ["size_0_aligned"],
            "covered_case_ids": ["size_0_aligned"],
            "missing_case_ids": [],
            "coverage": 1.0,
        },
    })

    report = CandidateVerifier(client).verify("old", "new", plan=_plan())

    assert report.status == "verified"
    assert client.matrix["floating_point_policy"] == FloatingPointPolicy.EXACT.value
    assert {item["case_id"] for item in client.matrix["inputs"]} >= {
        "size_0_aligned", "misaligned", "alias_exact", "special_fp"
    }


def test_reduction_plan_uses_reduction_specific_fp_policy() -> None:
    client = _MatrixClient({
        "success": True,
        "validation_passed": True,
        "verification_matrix": {"required": True, "verified": True},
    })

    CandidateVerifier(client).verify("old", "new", plan=_plan("reduction"))

    assert client.matrix["floating_point_policy"] == "reduction"
    assert client.matrix["relative_tolerance"] is not None


def test_missing_required_matrix_coverage_is_unsafe() -> None:
    client = _MatrixClient({
        "success": True,
        "validation_passed": True,
        "verification_matrix": {
            "required": True,
            "verified": False,
            "missing_case_ids": ["alias_backward"],
        },
    })

    report = CandidateVerifier(client).verify("old", "new", plan=_plan())

    assert report.status == "unsafe"
    assert report.stage == "verification_matrix"


def test_runner_matrix_failure_is_unsafe_not_a_value_mismatch() -> None:
    client = _MatrixClient({
        "success": True,
        "validation_passed": False,
        "failure_stage": "verification_matrix",
        "verification_matrix": {
            "required": True,
            "verified": False,
            "missing_case_ids": ["special_fp"],
        },
    })

    report = CandidateVerifier(client).verify("old", "new", plan=_plan())

    assert report.status == "unsafe"
    assert report.stage == "verification_matrix"

