from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_search_v2 import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


@pytest.mark.parametrize("case", ["s231", "s235", "s275", "s1232", "s256", "s126", "s2102"])
def test_all_provider_families_return_exact_source_bound_candidate(case):
    text = (SOURCES / f"{case}.cpp").read_text(encoding="utf-8")
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"], result
    assert result["verification_required"]
    (item,) = result["proposals"]
    candidate = materialize(text, description, item["request"])
    assert candidate != text
    assert candidate.endswith(text[text.rindex("tsvc_observed_scalar") :])
    assert not propose(text + "\n", description)["supported"]
