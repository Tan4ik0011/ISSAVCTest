import json

import pytest

from eval.tsvc151 import typed_value_repair as pilot


def test_corrective_budget_preserves_all_costs_and_only_adds_declared_resources():
    prior = {
        "calls": 16,
        "tokens": 142624,
        "seconds": 2900.927394390106,
        "compilation_requests": 13,
        "experiments": 4,
        "candidates": 0,
        "lookups": 0,
    }
    left = pilot.remaining_budget(prior)
    assert left["calls"] == 1 and left["tokens"] == 10976
    assert left["seconds"] == pytest.approx(699.072605609894)
    assert left["compilation_requests"] == 1
    assert left["experiments"] == 2 and left["candidates"] == 2
    assert prior["calls"] == 16 and prior["tokens"] == 142624
    with pytest.raises(ValueError, match="never reset"):
        pilot.remaining_budget({**prior, "calls": 18})


def test_host_validation_rejects_oversize_output_even_if_server_ignores_schema():
    action = {
        "action": "revise",
        "patch_id": "current",
        "edits": [{"old": "x = 0;", "new": "x = 1;"}],
        "reason": "observed error",
    }
    assert pilot.parse_action(json.dumps(action)) == action
    with pytest.raises(ValueError, match="Reason exceeds"):
        pilot.parse_action(json.dumps({**action, "reason": "x" * 225}))
    with pytest.raises(ValueError, match="Edits exceed"):
        pilot.parse_action(json.dumps({**action, "edits": action["edits"] * 5}))
    with pytest.raises(ValueError, match="Edits exceed"):
        pilot.parse_action(
            json.dumps({**action, "edits": [{"old": "x" * 385, "new": "y"}]})
        )


def test_new_input_code_and_source_facts_are_snapshotted_without_changing_parent():
    hashes = pilot.hashes()
    for name in ("typed_value_repair.py", "source_task_brief.py", "last_value_repair.py"):
        assert "eval/tsvc151/" + name in hashes
    assert pilot.PARENT.name == "run-last"
    assert pilot.CONTEXT_ORIGIN.name == "run-reference-final"
