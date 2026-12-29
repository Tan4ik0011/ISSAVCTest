import copy
import json

import pytest

from eval.tsvc151 import node_edits
from eval.tsvc151 import write_focus_pilot as focus


@pytest.fixture
def observed():
    replacement = (
        "j = -1;\nfor (int i=0; i<n; i+=8) {\n"
        "__m256 vres = _mm256_add_ps(vb, vd);\n"
        "_mm256_storeu_ps(&a[j], vres);\nj += 8;\n}"
    )
    current = {
        "patch_id": "a" * 64,
        "candidate_sha256": "b" * 64,
        "request": {"replacement": replacement},
    }
    snippets = [
        ("statement", "j = -1;"),
        ("expression", "-1"),
        ("statement", "__m256 vres = _mm256_add_ps(vb, vd);"),
        ("expression", "_mm256_add_ps(vb, vd)"),
        ("statement", "_mm256_storeu_ps(&a[j], vres);"),
        ("expression", "&a[j]"),
        ("statement", "j += 8;"),
    ]
    targets = []
    for kind, code in snippets:
        start = replacement.index(code)
        targets.append(
            {"kind": kind, "code": code, "start_byte": start, "end_byte": start + len(code)}
        )
    catalog = node_edits.build_catalog(current, targets)
    catalog["binding"] = {"source_sha256": "c" * 64}
    trace = {
        "status": "traced",
        "fidelity_passed": True,
        "trace_complete": True,
        "binding": {"source_sha256": "c" * 64, "candidate_sha256": "b" * 64},
        "feedback": {
            "source": {"first_write": {"element_offset": "0"}},
            "candidate": {
                "first_write": {
                    "element_offset": "-1",
                    "statement": "_mm256_storeu_ps(&a[j], vres);",
                    "index_expression": "j",
                    "index_values": {"i": "0", "j": "-1"},
                },
            },
        },
    }
    return current, catalog, trace


def test_only_observed_write_and_index_setup_are_selectable(observed):
    current, catalog, trace = observed
    before = copy.deepcopy(catalog)
    selected = focus.focused_catalog(current, catalog, trace)
    codes = {t["code"] for t in selected["targets"]}
    assert codes == {"j = -1;", "-1", "_mm256_storeu_ps(&a[j], vres);", "&a[j]", "j += 8;"}
    assert catalog == before
    schema = focus.focused_response_format(current, catalog, trace)
    ids = schema["schema"]["oneOf"][0]["properties"]["edits"]["items"]["properties"][
        "target_id"
    ]["enum"]
    assert set(ids) == {t["target_id"] for t in selected["targets"]}


def test_trace_is_current_only_for_exact_source_and_candidate(observed):
    current, catalog, trace = observed
    assert focus.trace_feedback(current, catalog, trace)["scope"] == "current"
    changed = {**current, "candidate_sha256": "d" * 64}
    stale = focus.trace_feedback(changed, catalog, trace)
    assert stale["scope"] == "historical"
    assert "observations" not in stale
    changed_catalog = {**catalog, "binding": {"source_sha256": "e" * 64}}
    assert focus.trace_feedback(current, changed_catalog, trace)["scope"] == "historical"
    assert focus.focused_catalog(changed, catalog, trace) == catalog


def test_messages_use_same_focus_without_supplying_replacement_math(observed, monkeypatch):
    current, catalog, trace = observed
    monkeypatch.setattr(focus, "_TRACE", trace)
    monkeypatch.setattr(
        focus,
        "_MESSAGES",
        lambda *_: [
            {
                "role": "user",
                "content": json.dumps({"editable_targets": catalog["targets"]}),
            }
        ],
    )
    result = focus.messages({}, current, catalog, {}, {})
    packet = json.loads(result[-1]["content"])
    assert {t["code"] for t in packet["editable_targets"]} == {
        t["code"] for t in focus.focused_catalog(current, catalog, trace)["targets"]
    }
    assert packet["write_trace"]["observations"] == trace["feedback"]
    assert "suggested_code" not in json.dumps(packet)


def test_failed_trace_stops_before_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(focus, "load_diagnostic", lambda _: {"status": "failed"})
    monkeypatch.setattr(
        focus.feedback, "prepare", lambda _: pytest.fail("must not prepare")
    )
    with pytest.raises(ValueError, match="trace"):
        focus.prepare(tmp_path / "run", tmp_path / "diagnostic")


def test_schema_and_host_guard_share_focus_and_configuration_restores(
    observed, monkeypatch
):
    current, catalog, trace = observed
    monkeypatch.setattr(focus, "load_diagnostic", lambda _: trace)
    monkeypatch.setattr(focus, "_validate_parent_binding", lambda _: None)
    original_schema = focus.pilot.node_edits.response_format
    original_apply = focus.pilot.node_edits.apply_edit
    original_messages = focus.pilot.messages
    with focus.configured(focus.DIAGNOSTIC):
        assert focus.pilot.CAPS["calls"] == 29
        assert focus.pilot.CAPS["tokens"] == 249600
        assert focus.pilot.ALLOWANCE["calls"] == 3
        assert focus.pilot.ALLOWANCE["tokens"] == 24000
        assert focus.pilot.ALLOWANCE["seconds"] == 900
        schema = focus.pilot.node_edits.response_format(catalog)
        assert schema == focus.focused_response_format(current, catalog, trace)
        outside = next(t for t in catalog["targets"] if t["code"].startswith("__m256"))
        action = {
            "action": "revise",
            "patch_id": "current",
            "reason": "model's own proposal",
            "edits": [{"target_id": outside["target_id"], "code": "__m256 vres = vd;"}],
        }
        with pytest.raises(ValueError, match="outside measured write focus"):
            focus.pilot.node_edits.apply_edit(current, catalog, action)
    assert focus.pilot.node_edits.response_format is original_schema
    assert focus.pilot.node_edits.apply_edit is original_apply
    assert focus.pilot.messages is original_messages


@pytest.mark.parametrize("field", ["fidelity_passed", "trace_complete"])
def test_partial_native_trace_is_rejected(observed, field):
    trace = copy.deepcopy(observed[2])
    trace[field] = False
    with pytest.raises(ValueError, match="trace did not complete"):
        focus._validate_trace(trace)


def test_configuration_restores_after_dispatch_exception(observed, monkeypatch):
    monkeypatch.setattr(focus, "load_diagnostic", lambda _: observed[2])
    monkeypatch.setattr(focus, "_validate_parent_binding", lambda _: None)
    original_configure = focus.feedback.configure
    original_caps = focus.pilot.CAPS
    original_schema = focus.pilot.node_edits.response_format
    with pytest.raises(RuntimeError, match="dispatch failed"):
        with focus.configured(focus.DIAGNOSTIC):
            raise RuntimeError("dispatch failed")
    assert focus.feedback.configure is original_configure
    assert focus.pilot.CAPS is original_caps
    assert focus.pilot.node_edits.response_format is original_schema


def test_wrong_initial_candidate_is_rejected(observed, monkeypatch):
    current, _, trace = observed
    monkeypatch.setattr(
        focus.pilot.base,
        "read",
        lambda path: (
            {"source_sha256": trace["binding"]["source_sha256"]}
            if path.name == "protocol.json"
            else [{"proposal": current}]
        ),
    )
    trace = copy.deepcopy(trace)
    trace["binding"].update(case_id=focus.pilot.base.CASE, candidate_sha256="f" * 64)
    with pytest.raises(ValueError, match="saved parent candidate"):
        focus._validate_parent_binding(trace)
