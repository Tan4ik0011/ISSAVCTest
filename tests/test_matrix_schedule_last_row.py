from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_last_row import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

TEXT = (Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s257.cpp").read_text()


def test_hoists_final_row_and_keeps_rounded_intermediate():
    desc = describe_source(TEXT)
    (item,) = propose(TEXT, desc)["proposals"]
    code = materialize(TEXT, desc, item["request"])
    assert "const int j = LEN_2D - 1;" in code
    assert "const float isac_cell_value = aa[j][i] - a[i-1];" in code
    assert "aa[j][i] = isac_cell_value + bb[j][i];" in code


def test_independent_family_member_rectangular_bounds_multiple_state_reads():
    prefix = TEXT.split("float s257(")[0]
    code = (
        prefix
        + """float other(int n, void* arg_info) {
    for (int cidx = 3; cidx < 21; ++cidx) {
        for (int ridx = 2; ridx < 9; ++ridx) {
            x[cidx] = cc[cidx][ridx] * x[cidx-1] + d[ridx];
            tt[ridx][cidx] = x[cidx] / (x[cidx] + tt[ridx][cidx]);
        }
    }
    return 1.;
}"""
    )
    (item,) = propose(code, describe_source(code))["proposals"]
    replacement = item["request"]["replacement"]
    assert "const int ridx = 9 - 1;" in replacement
    assert "isac_cell_value / (isac_cell_value + tt[ridx][cidx])" in replacement


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("a[i-1]", "a[i]"),
        ("aa[j][i] -", "aa[i][j] -"),
        ("aa[j][i] -", "aa[j][i-1] -"),
        ("a[i] + bb", "a[i-1] + bb"),
        ("aa[j][i] = a", "aa[i][j] = a"),
        ("i = 1;", "i = 0;"),
        ("j < LEN_2D", "j < i"),
        ("j < LEN_2D", "j < 015"),
        ("aa[j][i] = a[i]", "a[i-1] = a[i]; aa[j][i] = a[i]"),
        ("void* arg_info", "real_t *a"),
        ("a[i-1]", "a[i-1]++"),
        ("a[i-1]", "(a[i-1] + __LINE__)"),
        ("return 0.;", "return __LINE__;"),
    ],
)
def test_refuses_dependence_or_unproved_bindings(old, new):
    code = TEXT.replace(old, new)
    assert not propose(code, describe_source(code))["supported"]


def test_reordering_must_not_shadow_original_outer_limit():
    header, body = TEXT.split("float s257(")
    code = (
        header + "float s257(" + body.replace("j < LEN_2D", "j < 3").replace("j", "LEN_2D")
    )
    assert not propose(code, describe_source(code))["supported"]
