import json

import pytest

from eval.tsvc151 import repair_dialogue as dialogue


def test_revision_changes_only_unique_literal_excerpts_and_retains_source_region():
    previous = {
        "patch_id": "p",
        "request": {
            "claim": "check",
            "region_id": "r",
            "replacement": "int count=0;\nfor(int t=0;t<n;++t)count+=t;",
            "headers": [],
            "inputs": [],
        },
    }
    action = {
        "action": "revise",
        "patch_id": "p",
        "reason": "scope error",
        "edits": [{"old": "int count=0;\n", "new": ""}],
    }
    changed, meta = dialogue.apply_revision(previous, action)
    assert changed["region_id"] == "r"
    assert changed["replacement"] == "for(int t=0;t<n;++t)count+=t;"
    assert meta["parent_patch_id"] == "p"
    assert previous["request"]["replacement"].startswith("int count")


@pytest.mark.parametrize("old,new", [("x", "x"), ("x", "y"), ("absent", "y")])
def test_revision_rejects_noop_ambiguous_or_missing_excerpt(old, new):
    previous = {
        "patch_id": "p",
        "request": {"claim": "c", "region_id": "r", "replacement": "x+x"},
    }
    with pytest.raises(ValueError):
        dialogue.apply_revision(
            previous,
            {"patch_id": "p", "reason": "fix", "edits": [{"old": old, "new": new}]},
        )


def test_analysis_is_labelled_as_model_assumptions_and_old_error_survives():
    analysis = {
        "action": "analyze",
        "region_id": "r",
        "reads": ["input"],
        "writes": ["output"],
        "index_updates": ["increment"],
        "dependencies": ["unknown"],
    }
    history = [
        {
            "turn": 0,
            "action": analysis,
            "result": {"status": "analysis_recorded"},
            "remaining": {},
        },
        {
            "turn": 1,
            "action": {"action": "hypothesis"},
            "result": {
                "status": "compile_failed",
                "diagnostics": ["redefinition of variable count"],
            },
            "proposal": {"region_id": "r", "replacement": "int count=0;"},
            "remaining": {},
        },
        {
            "turn": 2,
            "action": {"action": "revise", "patch_id": "p"},
            "result": {
                "status": "counterexample",
                "counterexample": {"input_recipe": {"n": 40, "arrays": {"a": "80000000"}}},
            },
            "proposal": {"region_id": "r", "replacement": "count=0;"},
            "remaining": {"model_calls": 3},
        },
    ]
    messages = dialogue.build_messages("system", {"source": "trusted"}, history)
    text = json.dumps(messages)
    assert messages[1]["content"] == '{"source":"trusted"}'
    assert "model_assumptions_unverified" in text
    assert "redefinition of variable count" in text
    assert "count=0;" in text
    assert "80000000" in text


def test_schema_does_not_accept_original_or_regenerated_candidate():
    with pytest.raises(ValueError):
        dialogue.parse_action('{"action":"candidate","code":"new function"}')
    with pytest.raises(ValueError):
        dialogue.parse_action(
            '{"action":"hypothesis","region_id":"r","claim":"c","replacement":"x","original":"fake"}'
        )


def test_regenerating_whole_nontrivial_body_is_rejected():
    text = "long_statement;\n" * 20
    previous = {
        "patch_id": "p",
        "request": {"claim": "c", "region_id": "r", "replacement": text},
    }
    with pytest.raises(ValueError, match="minimal-edit"):
        dialogue.apply_revision(
            previous,
            {
                "patch_id": "p",
                "reason": "rewrite",
                "edits": [{"old": text, "new": "different_statement;"}],
            },
        )
