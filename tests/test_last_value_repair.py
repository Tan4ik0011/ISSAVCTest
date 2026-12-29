import pytest

from eval.tsvc151 import last_value_repair as pilot


def test_output_reservation_fits_remaining_paid_budget():
    assert pilot.output_budget(4000, 6768) == 2048
    assert pilot.output_budget(6000, 6768) == 768
    with pytest.raises(ValueError, match="Insufficient carried"):
        pilot.output_budget(6500, 6768)


def test_plain_current_cpp_is_not_escaped_or_replaced_by_source():
    source = "float f(){\nreturn 1;\n}"
    current = {"request": {"replacement": "x = 2;\nx += 1;", "claim": "old claim"}}
    region = {
        "visible_declarations": [{"code": "int x;"}],
        "preserved_before": "float f(){int x;",
        "preserved_after": "return x;}",
    }
    text = pilot.build_prompt(
        source,
        current,
        region,
        {"exact": True},
        {"counterexample": {"offset": -4}},
        {},
        {"entries": []},
    )
    assert "```cpp\nx = 2;\nx += 1;\n```" in text
    assert "x = 2;\\nx += 1;" not in text
    assert "old claim" not in text
    assert source in text and "Declarations already in scope" in text
    assert "offset" in text and "-4" in text
