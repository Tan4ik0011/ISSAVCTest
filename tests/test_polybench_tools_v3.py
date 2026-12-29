import json
from pathlib import Path

import pytest

from eval import polybench_tools_v3 as tools


def test_hypothesis_is_required_before_any_code_or_generator_request():
    with pytest.raises(ValueError, match="First state"):
        tools.parse_action(
            '{"action":"list_transformations"}', hypothesis_done=False, available={}
        )
    result = tools.parse_action(
        '{"action":"hypothesis","hypothesis":"investigate reported dependence"}',
        hypothesis_done=False,
        available={},
    )
    assert result["action"] == "hypothesis"


def test_generated_candidate_id_must_have_been_returned_by_tool():
    action = json.dumps({"action": "check_generated", "proposal_id": "unknown"})
    with pytest.raises(ValueError):
        tools.parse_action(action, hypothesis_done=True, available={})
    assert (
        tools.parse_action(action, hypothesis_done=True, available={"unknown": {}})[
            "proposal_id"
        ]
        == "unknown"
    )


def test_generator_reads_current_source_and_does_not_load_old_candidates():
    root = Path(__file__).resolve().parents[1] / "examples/polybench"
    text = next(root.rglob("2mm.c")).read_text()
    result = tools.proposals(text)
    (item,) = result["proposals"]
    assert item["stages"] == 2 and "unverified" in item["status"]
    assert item["replacement"] != text
    unsupported = tools.proposals(next(root.rglob("gemm.c")).read_text())
    assert unsupported["proposals"] == [] and unsupported["unsupported_reason"]


@pytest.mark.parametrize(
    "bad",
    [
        '{"action":"finish","reason":"a","passed":true}',
        '{"action":"list_transformations","action":"finish"}',
        '{"action":"finish","reason":null}',
    ],
)
def test_self_certification_duplicate_keys_and_invalid_schema_are_rejected(bad):
    with pytest.raises(ValueError):
        tools.parse_action(bad, hypothesis_done=True, available={})
