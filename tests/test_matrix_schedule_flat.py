from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_flat import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

ROOT = Path(__file__).resolve().parents[1]


def source():
    return (ROOT / "eval/tsvc151/sources/s125.cpp").read_text(encoding="utf-8")


def change(text, old, new):
    prefix, marker, kernel = text.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    assert old in kernel
    return prefix + marker + kernel.replace(old, new)


def check(text):
    return propose(text, describe_source(text))


def affine_source(index="i + j * LEN_2D"):
    text = change(source(), "int k;\nk = -1;\n", "")
    text = change(text, "k++;", "")
    return change(text, "flat_2d_array[k]", f"flat_2d_array[{index}]")


def test_counter_store_derives_full_domain_and_restores_final_counter():
    text = source()
    result = check(text)
    assert result["supported"], result
    proposal = result["proposals"][0]
    metadata = proposal["metadata"]
    assert (metadata["flat_index_min"], metadata["flat_index_max"]) == (0, 65535)
    assert metadata["final_counter"] == 65535
    assert metadata["counter_eliminated"] is True
    assert metadata["interchanged"] is False
    candidate = materialize(text, describe_source(text), proposal["request"])
    assert "aa[i][j] + bb[i][j] * cc[i][j]" in candidate
    assert "k = 65535;" in candidate
    assert "k++;" not in candidate
    assert "tsvc_observed_scalar = 0.;\nreturn 0.;" in candidate


@pytest.mark.parametrize(
    ("outer_lower", "outer_upper", "inner_lower", "inner_upper", "initial"),
    [(0, 128, 0, 96, -1), (2, 9, 3, 14, 7), (5, 8, 0, 40, 1)],
)
def test_counter_formula_matches_original_enumeration_for_subranges(
    outer_lower, outer_upper, inner_lower, inner_upper, initial
):
    text = source()
    for old, new in (
        ("i = 0", f"i = {outer_lower}"),
        ("i < LEN_2D", f"i < {outer_upper}"),
        ("j = 0", f"j = {inner_lower}"),
        ("j < LEN_2D", f"j < {inner_upper}"),
        ("k = -1", f"k = {initial}"),
    ):
        text = change(text, old, new)
    result = check(text)
    assert result["supported"], result
    meta = result["proposals"][0]["metadata"]
    a, b, c = meta["flat_affine_coefficients"]
    counter = initial
    for outer in range(outer_lower, outer_upper):
        for inner in range(inner_lower, inner_upper):
            counter += 1
            assert a * outer + b * inner + c == counter
    assert meta["final_counter"] == counter


def test_postincrement_and_inline_counter_initializer_are_derived():
    text = change(source(), "int k;\nk = -1;", "int position = 0;")
    text = change(
        text,
        "k++;\n                flat_2d_array[k] = aa[i][j] + bb[i][j] * cc[i][j];",
        "flat_2d_array[position] = aa[i][j] + bb[i][j] * cc[i][j];\nposition++;",
    )
    result = check(text)
    assert result["supported"], result
    assert result["proposals"][0]["metadata"]["final_counter"] == 65536


def test_affine_column_major_store_interchanges_independent_axes():
    text = affine_source()
    for name in ("aa", "bb", "cc"):
        text = change(text, f"{name}[i][j]", f"{name}[j][i]")
    result = check(text)
    assert result["supported"], result
    item = result["proposals"][0]
    replacement = item["request"]["replacement"]
    assert replacement.index("for (int j") < replacement.index("for (int i")
    assert "flat_2d_array[i + j * LEN_2D] = aa[j][i] + bb[j][i] * cc[j][i]" in replacement
    assert item["metadata"]["interchanged"] is True


def test_affine_subranges_and_holes_are_bounded_and_injective():
    text = affine_source("2 * i + 32 * j + 4")
    text = change(text, "i < LEN_2D", "i < 12")
    text = change(text, "j < LEN_2D", "j < 15")
    result = check(text)
    assert result["supported"], result
    meta = result["proposals"][0]["metadata"]
    assert meta["flat_index_min"] == 4
    assert meta["flat_index_max"] == 4 + 2 * 11 + 32 * 14


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("flat_2d_array[k]", "xx[k]"),
        ("aa[i][j]", "flat_2d_array[k-1]"),
        ("aa[i][j]", "aa[i-1][j]"),
        ("aa[i][j]", "aa[i][j] + k"),
        ("k++;", "k += 2;"),
        ("k++;", "if (n) k++;"),
        ("flat_2d_array[k]", "flat_2d_array[k++]"),
        ("k = -1;", "k = 1;"),
        ("k = -1;", "k = -2;"),
        ("k = -1;", "k = n;"),
        ("k = -1;", "k = 2147483647;"),
        ("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = k;"),
        ("int n,", "int LEN_2D,"),
        ("int n,", "real_t *flat_2d_array,"),
        ("int k;", "static int k;"),
    ],
)
def test_rejects_unproven_bounds_effects_aliases_and_dependencies(old, new):
    assert not check(change(source(), old, new))["supported"]


@pytest.mark.parametrize(
    "index",
    [
        "i + j",
        "i * j",
        "i / 2 + j * 256",
        "i + j * 512",
        "i - j",
        "2147483647 + i + j * 256",
    ],
)
def test_rejects_noninjective_out_of_bounds_and_overflowing_affine_indices(index):
    assert not check(affine_source(index))["supported"]


def test_rejects_stale_or_forged_region_description():
    text = source()
    description = describe_source(text)
    assert not propose(text + "\n", description)["supported"]
    description["regions"] = []
    assert not propose(text, description)["supported"]


def test_renamed_loop_and_counter_identifiers_are_not_case_recipes():
    text = source()
    import re

    prefix, marker, kernel = text.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    for old, new in (("i", "row_axis"), ("j", "column_axis"), ("k", "position")):
        kernel = re.sub(r"\b" + old + r"\b", new, kernel)
    assert check(prefix + marker + kernel)["supported"]
