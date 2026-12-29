from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_induction import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCE = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s126.cpp"


def source():
    return SOURCE.read_text(encoding="utf-8")


def check(text):
    return propose(text, describe_source(text))


def test_eliminates_counter_with_exact_source_bound_indices_and_final_value():
    text = source()
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"], result
    item = result["proposals"][0]
    meta = item["metadata"]
    assert (meta["flat_index_min"], meta["flat_index_max"]) == (0, 65534)
    assert meta["final_counter"] == 65537
    candidate = materialize(text, description, item["request"])
    assert "k = 65537;" in candidate
    assert "bb[j-1][i] + flat_2d_array[" in candidate
    replacement = item["request"]["replacement"]
    assert replacement.index("for (int j") < replacement.index("for (int i")
    assert "++k" not in replacement


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("i = 0", "i = 2"),
        ("j = 1", "j = 2"),
        ("i < LEN_2D", "i < 128"),
        ("j < LEN_2D", "j < 128"),
        ("k = 1;", "k = 2;"),
    ],
)
def test_derives_affine_counter_for_subranges_instead_of_hardcoding_256(old, new):
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    text = prefix + marker + kernel.replace(old, new)
    result = check(text)
    assert result["supported"], result
    meta = result["proposals"][0]["metadata"]
    counter = 2 if old == "k = 1;" else 1
    for column in range(meta["column_lower"], meta["column_lower"] + meta["column_count"]):
        for row in range(meta["row_lower"], meta["row_lower"] + meta["row_count"]):
            derived = (
                meta["flat_index_min"]
                + (column - meta["column_lower"]) * meta["column_stride"]
                + row
                - meta["row_lower"]
            )
            assert counter - 1 == derived
            counter += 1
        counter += 1
    assert counter == meta["final_counter"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("k = 1;", "k = 3;"),
        ("k = 1;", "k = -1;"),
        ("++k;", "k += 2;"),
        ("++k;", "if (n) ++k;"),
        ("k-1", "k"),
        ("k-1", "k-2"),
        ("cc[j][i]", "cc[j][i] * k"),
        ("bb[j-1][i]", "bb[j-1][i+1]"),
        ("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = k;"),
        ("int n,", "int LEN_2D,"),
        ("int n,", "real_t *flat_2d_array,"),
        ("j = 1", "j = 0"),
    ],
)
def test_rejects_changed_counter_effects_indices_and_aliases(old, new):
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    assert not check(prefix + marker + kernel.replace(old, new))["supported"]


def test_renaming_does_not_choose_formula_and_stale_description_is_rejected():
    text = source().replace("float s126(", "float renamed(")
    description = describe_source(text)
    assert propose(text, description)["supported"]
    assert not propose(text + "\n", description)["supported"]
