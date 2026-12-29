import hashlib
import os
import shutil

import pytest

from Backend.numerical_contract import contract as numerical_contract
from Backend.verification.fission_certificate import certify_fission

pytestmark = pytest.mark.integration

SIGNATURE = (
    "void kernel(float* __restrict a, float* __restrict b, "
    "float* __restrict c, int n) {\n"
)
ORIGINAL = SIGNATURE + """  for (int i = 0; i < n; ++i) {
    a[i] = a[i] + b[i];
    b[i] = a[i] * c[i];
  }
}
"""
CANDIDATE = SIGNATURE + """  for (int j = 0; j < n; ++j) {
    a[j] = a[j] + b[j];
  }
  for (int k = 0; k < n; ++k) {
    b[k] = a[k] * c[k];
  }
}
"""
REORDERED = SIGNATURE + """  for (int k = 0; k < n; ++k) {
    b[k] = a[k] * c[k];
  }
  for (int j = 0; j < n; ++j) {
    a[j] = a[j] + b[j];
  }
}
"""


def provenance(source, function, bindings, vectorization):
    attributions = []
    for binding, vectorized in zip(bindings, vectorization, strict=True):
        destination = binding["destination"]
        attributions.append({
            "expression_id": binding["original_expression_id"],
            "semantic_key": binding["semantic_key"],
            "destination": destination,
            "status": "resolved",
            "vectorized": vectorized,
            "reason": "source_ir_machine_agree",
            "source": None,
            "ir_instructions": [],
            "machine_instructions": [],
        })
    return {
        "compiler": "Clang",
        "function": function,
        "status": "completed",
        "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "object_sha256": hashlib.sha256((source + "object").encode()).hexdigest(),
        "attributions": attributions,
    }


def test_fission_certificate_combines_fp_trace_order_and_expression_ids():
    result = certify_fission(ORIGINAL, CANDIDATE)
    assert result["status"] == "verified"
    assert result["reason"] == "fp_trace_order_and_expression_ids_verified"
    assert result["fp_status"] == "verified"
    assert result["fp_certificate"]["policy"] == "scalar_family_trace_v42"
    assert result["fp_certificate"]["numerical_contract_sha256"] == (
        numerical_contract("strict")["sha256"]
    )
    assert result["fission"]["order_analysis"]["status"] == "preserved"
    assert result["expression_status"] == "matched"
    assert len(result["expression_bindings"]) == 2
    assert all(
        item["original_expression_id"] == item["candidate_expression_id"]
        for item in result["expression_bindings"]
    )
    assert result["simd_evidence"]["status"] == "not_requested"
    assert not result["formal_proof"]


def test_fission_certificate_rejects_changed_dependence_order():
    result = certify_fission(ORIGINAL, REORDERED)
    assert result["status"] == "rejected"
    assert result["reason"] == "dependence_order_changed"
    assert result["fission"]["order_analysis"]["status"] == "violated"
    assert result["fp_status"] == "unknown"


def test_fission_certificate_does_not_invent_alias_assumptions():
    original = ORIGINAL.replace(" __restrict", "")
    candidate = CANDIDATE.replace(" __restrict", "")
    result = certify_fission(original, candidate)
    assert result["status"] == "unknown"
    assert result["reason"] == "independent_fp_trace_not_verified"
    assert result["fission"]["order_analysis"]["status"] == "preserved"
    assert result["expression_status"] == "matched"


def test_fission_certificate_links_lost_and_gained_simd_without_speedup_claim():
    baseline = certify_fission(ORIGINAL, CANDIDATE)
    bindings = baseline["expression_bindings"]
    before = provenance(ORIGINAL, "kernel", bindings, [True, False])
    after = provenance(CANDIDATE, "kernel", bindings, [False, True])
    result = certify_fission(
        ORIGINAL, CANDIDATE,
        before_provenance=before, after_provenance=after,
    )
    assert result["status"] == "verified"
    assert result["simd_evidence"]["status"] == "completed"
    transitions = result["simd_evidence"]["transitions"]
    a_id = bindings[0]["original_expression_id"]
    b_id = bindings[1]["original_expression_id"]
    assert transitions[a_id]["transition"] == "lost"
    assert transitions[b_id]["transition"] == "gained"
    assert "speedup" in result["simd_evidence"]["scope"]


def test_simd_unknown_does_not_change_independent_fp_verdict():
    baseline = certify_fission(ORIGINAL, CANDIDATE)
    bindings = baseline["expression_bindings"]
    before = provenance(ORIGINAL, "kernel", bindings, [True, True])
    after = provenance(CANDIDATE, "kernel", bindings, [True, True])
    after["attributions"][0]["status"] = "unknown"
    after["attributions"][0]["vectorized"] = None
    result = certify_fission(
        ORIGINAL, CANDIDATE,
        before_provenance=before, after_provenance=after,
    )
    assert result["status"] == "verified"
    assert result["simd_evidence"]["status"] == "unknown"
    assert result["simd_evidence"]["reason"] == "unresolved_simd_transition"


def test_provenance_from_another_source_cannot_be_linked():
    baseline = certify_fission(ORIGINAL, CANDIDATE)
    bindings = baseline["expression_bindings"]
    before = provenance(ORIGINAL, "kernel", bindings, [True, True])
    after = provenance(CANDIDATE, "kernel", bindings, [True, True])
    before["source_sha256"] = "0" * 64
    result = certify_fission(
        ORIGINAL, CANDIDATE,
        before_provenance=before, after_provenance=after,
    )
    assert result["status"] == "verified"
    assert result["simd_evidence"]["status"] == "unknown"
    assert result["simd_evidence"]["reason"] == "original_provenance_binding_mismatch"


@pytest.mark.skipif(
    os.name != "posix" or not shutil.which("clang++") or not shutil.which("objdump"),
    reason="native Clang/ELF toolchain is required",
)
def test_native_fission_certificate_with_paired_provenance():
    import clang.cindex

    from Backend.analyzer import setup_clang
    from Backend.verification.expression_provenance import build_clang_provenance

    setup_clang()
    try:
        clang.cindex.Index.create()
    except clang.cindex.LibclangError:
        pytest.skip("working libclang is required")
    before = build_clang_provenance(ORIGINAL, "kernel")
    after = build_clang_provenance(CANDIDATE, "kernel")
    result = certify_fission(
        ORIGINAL, CANDIDATE,
        before_provenance=before, after_provenance=after,
    )
    assert result["status"] == "verified"
    assert result["simd_evidence"]["status"] in {"completed", "unknown"}
    assert set(result["simd_evidence"]["transitions"]) == {
        item["original_expression_id"] for item in result["expression_bindings"]
    }
