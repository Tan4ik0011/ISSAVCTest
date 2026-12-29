from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_search import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


@pytest.mark.parametrize("case", ["s231", "s235", "s275", "s1232"])
def test_shared_entrypoint_returns_source_bound_patch_across_families(case):
    text = (SOURCES / f"{case}.cpp").read_text(encoding="utf-8")
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"]
    assert result["verification_required"]
    assert result["unchanged_source_is_an_option"]
    (item,) = result["proposals"]
    candidate = materialize(text, description, item["request"])
    assert candidate != text
    assert len(item["proposal_id"]) == 64
    assert not propose(text + "\n", description)["supported"]


def test_unknown_dependency_reports_rejections_instead_of_bypassing_checks():
    text = (SOURCES / "s235.cpp").read_text(encoding="utf-8")
    text = text.replace("a[i];", "a[j];")
    result = propose(text, describe_source(text))
    assert not result["supported"]
    assert result["proposals"] == []
    assert all(result["unsupported_reason"].values())
