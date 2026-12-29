"""Structural node edits use the current TU without requiring a clean compile."""

from __future__ import annotations

import os
import sys

import pytest

from Backend.candidate_patch import digest
from eval.tsvc151 import node_patch_native as native
from eval.tsvc151.node_edits import build_catalog


@pytest.fixture
def proposal():
    source = "void f(int n,float*a){int j;for(int i=0;i<n;++i){a[i]=i;}}"
    description = native.describe_source(source)
    region = next(r for r in description["regions"] if r["kind"] == "FOR_STMT")
    request = {
        "claim": "repair the saved replacement",
        "region_id": region["region_id"],
        "replacement": "int j = -1;\nfor(int i=0;i<n;++i){float value i; a[i]=i;}",
        "headers": [],
        "inputs": [],
    }
    candidate = native.materialize(source, description, request)
    return source, {
        "patch_id": "a" * 64,
        "candidate_sha256": digest(candidate),
        "request": request,
    }


def action_for(catalog, code, replacement):
    target = next(t for t in catalog["targets"] if t["code"] == code)
    return {
        "action": "revise",
        "patch_id": "current",
        "reason": "repair syntax",
        "edits": [{"target_id": target["target_id"], "code": replacement}],
    }


def test_recovery_catalog_offers_whole_malformed_statement(proposal):
    source, current = proposal
    result = native.describe_nodes(source, current)
    malformed = next(t for t in result["targets"] if t["code"] == "float value i;")
    assert malformed["kind"] == "statement"
    assert malformed["selection_basis"] == "conservative_statement_tokens"
    assert any(t["code"] == "int j = -1;" for t in result["targets"])
    assert not any(t["code"].startswith("for(") for t in result["targets"])
    assert result["compiler_invocations"] == result["runtime_invocations"] == 0


def test_one_repaired_statement_can_leave_other_compile_error(proposal):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    action = action_for(catalog, "int j = -1;", "j = -1;")
    result = native.validate_nodes(source, current, catalog, action)
    assert result["structural_validated"] is True
    assert "float value i;" in result["updated_request"]["replacement"]
    assert result["diagnostics"]
    assert result["compiler_invocations"] == result["runtime_invocations"] == 0


def test_null_statement_can_remove_duplicate_declaration(proposal):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    result = native.validate_nodes(
        source, current, catalog, action_for(catalog, "int j = -1;", ";")
    )
    assert result["structural_validated"] is True
    assert result["updated_request"]["replacement"].startswith(";\nfor")


def test_simultaneous_edits_keep_byte_offsets_after_length_changes(proposal):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    first = action_for(catalog, "int j = -1;", "  j = -1;  ")
    second = action_for(catalog, "float value i;", "float value = i;")
    first["edits"] += second["edits"]
    result = native.validate_nodes(source, current, catalog, first)
    assert result["structural_validated"] is True
    assert result["updated_request"]["replacement"].startswith("  j = -1;  \nfor")
    assert "float value = i;" in result["updated_request"]["replacement"]


@pytest.mark.parametrize(
    "code", ["i; a[0]", "i // swallow following code", "[]{return 0;}()"]
)
def test_expression_targets_reject_extra_tokens_comments_and_helpers(proposal, code):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    target = next(
        t for t in catalog["targets"] if t["kind"] == "expression" and t["code"] == "a[i]"
    )
    action = {
        "action": "revise",
        "patch_id": "current",
        "reason": "invalid expression",
        "edits": [{"target_id": target["target_id"], "code": code}],
    }
    result = native.validate_nodes(source, current, catalog, action)
    assert result["structural_validated"] is False


def test_fixed_outer_declaration_is_not_in_current_catalog(proposal):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    raw = current["request"]["replacement"].encode()
    assert not any(t["code"] == "int j;" for t in catalog["targets"])
    assert all(
        raw[t["start_byte"] : t["end_byte"]].decode() == t["code"]
        for t in catalog["targets"]
    )


def test_trivia_does_not_make_the_entire_replacement_selectable(proposal):
    source, current = proposal
    request = {**current["request"], "replacement": "\n  j = 0;\n "}
    candidate = native.materialize(source, native.describe_source(source), request)
    current = {**current, "request": request, "candidate_sha256": digest(candidate)}
    catalog = native.describe_nodes(source, current)
    assert not any(
        t["kind"] == "statement" and t["code"] == "j = 0;" for t in catalog["targets"]
    )


def test_native_entrypoint_requires_isolation_before_current_parse(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "1")
    monkeypatch.setattr(sys, "argv", ["node-native", "--output", str(tmp_path)])
    monkeypatch.setattr(native, "describe_nodes", lambda *_: pytest.fail("Parsed CURRENT"))
    with pytest.raises(RuntimeError, match="isolated runner"):
        native.main()


@pytest.mark.parametrize(
    "replacement", ["j = 0; a[0] = 9;", "{j = 0;}", "if(n) j=0;", "float value i;"]
)
def test_statement_replacement_requires_exactly_one_recognized_simple_statement(
    proposal, replacement
):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    result = native.validate_nodes(
        source, current, catalog, action_for(catalog, "int j = -1;", replacement)
    )
    assert result["structural_validated"] is False


def test_expression_rejects_statement_injection_and_preserves_exact_code(proposal):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    target = next(
        t for t in catalog["targets"] if t["kind"] == "expression" and t["code"] == "a[i]"
    )
    action = {
        "action": "revise",
        "patch_id": "current",
        "reason": "change address",
        "edits": [{"target_id": target["target_id"], "code": "a[i]; a[0]"}],
    }
    result = native.validate_nodes(source, current, catalog, action)
    assert result["structural_validated"] is False
    action["edits"][0]["code"] = "a[ i + 1 ]"
    result = native.validate_nodes(source, current, catalog, action)
    assert result["structural_validated"] is True
    assert "a[ i + 1 ]=i;" in result["updated_request"]["replacement"]


def test_current_candidate_hash_and_catalog_are_rechecked(proposal):
    source, current = proposal
    catalog = native.describe_nodes(source, current)
    changed = {**current, "candidate_sha256": "0" * 64}
    with pytest.raises(ValueError, match="candidate"):
        native.describe_nodes(source, changed)
    fake = build_catalog(
        current, [{"kind": "expression", "start_byte": 0, "end_byte": 3, "code": "int"}]
    )
    action = action_for(fake, "int", "float")
    result = native.validate_nodes(source, current, fake, action)
    assert result["structural_validated"] is False
    assert catalog["patch_id"] == current["patch_id"]


@pytest.mark.skipif(os.name != "posix", reason="SIMD metadata needs runner headers")
def test_runner_catalog_recovers_saved_simd_declaration():
    source = "void f(int n,float*a){for(int i=0;i<n;++i){a[i]=i;}}"
    description = native.describe_source(source)
    region = next(r for r in description["regions"] if r["kind"] == "FOR_STMT")
    patch = {
        "claim": "saved compile failure",
        "region_id": region["region_id"],
        "headers": ["immintrin.h"],
        "inputs": [],
        "replacement": "for(int i=0;i<n;i+=8){__m256 vres _mm256_add_ps("
        "_mm256_setzero_ps(),_mm256_setzero_ps());"
        "_mm256_storeu_ps(a+i,vres);}",
    }
    candidate = native.materialize(source, description, patch)
    current = {
        "patch_id": "a" * 64,
        "candidate_sha256": digest(candidate),
        "request": patch,
    }
    catalog = native.describe_nodes(source, current)
    code = "__m256 vres _mm256_add_ps(_mm256_setzero_ps(),_mm256_setzero_ps());"
    target = next(t for t in catalog["targets"] if t["code"] == code)
    assert target["selection_basis"] == "conservative_statement_tokens"
    result = native.validate_nodes(
        source,
        current,
        catalog,
        action_for(catalog, code, code.replace("vres ", "vres = ")),
    )
    assert result["structural_validated"] is True
