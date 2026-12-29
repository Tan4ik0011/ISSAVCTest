import re
from pathlib import Path

import pytest

from eval.tsvc151.matrix_family_registers import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

ROOT = Path(__file__).resolve().parents[1]


def source(case="s1119"):
    return (ROOT / f"eval/tsvc151/sources/{case}.cpp").read_text(encoding="utf-8")


def check(text):
    return propose(text, describe_source(text))


@pytest.mark.parametrize("case", ["s1119", "s231", "s275"])
def test_register_stripes_preserve_source_observations_and_row_order(case):
    original = source(case)
    description = describe_source(original)
    result = propose(original, description)
    assert result["supported"], result
    assert [p["metadata"]["stripe_columns"] for p in result["proposals"]] == [8, 16, 32]
    for proposal in result["proposals"]:
        meta = proposal["metadata"]
        assert meta["row_order_preserved"] and meta["every_row_result_stored"]
        assert meta["fp_tree_preserved"] and not meta["inactive_arithmetic"]
        assert proposal["request"]["headers"] == ["immintrin.h"]
        candidate = materialize(original, description, proposal["request"])
        assert "tsvc_observed_scalar = 0.;\nreturn 0.;" in candidate
        assert "_mm256_storeu_ps" in candidate
        assert "_mm256_add_ps" in candidate
        assert "fmadd" not in candidate
        assert candidate.count("__restrict") == original.count("__restrict")


def test_guard_mixed_blocks_retain_scalar_active_only_fallback():
    result = check(source("s275"))
    replacement = result["proposals"][0]["request"]["replacement"]
    assert "_CMP_GT_OQ" in replacement
    assert "== 255" in replacement and "else if (" in replacement
    assert "!= 0" in replacement
    assert "if (aa[0][i] > (real_t)0.)" in replacement
    assert "_mm256_mul_ps" in replacement
    assert result["proposals"][0]["metadata"]["guarded"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("i = 1", "i = 2"),
        ("j = 0", "j = 3"),
        ("j < LEN_2D", "j < 253"),
        ("i < LEN_2D", "i < 127"),
    ],
)
def test_bounds_are_derived_and_scalar_tail_handles_subranges(old, new):
    result = check(source().replace(old, new))
    assert result["supported"], result
    meta = result["proposals"][0]["metadata"]
    if old == "i = 1":
        assert meta["row_lower"] == 2
    elif old == "j = 0":
        assert meta["column_lower"] == 3
    elif old == "j < LEN_2D":
        assert meta["column_upper"] == 253
    else:
        assert meta["row_upper"] == 127
    assert "_tail" in result["proposals"][0]["request"]["replacement"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("i = 1", "i = 0"),
        ("aa[i-1][j]", "aa[i][j]"),
        ("aa[i-1][j]", "aa[i-1][j-1]"),
        ("aa[i-1][j]", "aa[j][i-1]"),
        ("bb[i][j]", "bb[j][i]"),
        ("j < LEN_2D", "j < 7"),
        ("aa[i-1][j] + bb[i][j]", "(double)aa[i-1][j] + bb[i][j]"),
        ("aa[i-1][j] + bb[i][j]", "aa[i-1][j] + aa[i-1][j]"),
        ("aa[i-1][j] + bb[i][j]", "f(aa[i-1][j], bb[i][j])"),
        ("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = aa[0][0];"),
        ("int n,", "real_t *bb,"),
    ],
)
def test_rejects_unproven_dependencies_types_aliases_and_observations(old, new):
    text = source()
    assert old in text
    assert not check(text.replace(old, new))["supported"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("aa[0][i]", "aa[1][i]"),
        (" > ", " >= "),
        ("(real_t)0.", "(real_t)1."),
        ("j = 1", "j = 0"),
    ],
)
def test_rejects_mutating_or_changed_guard(old, new):
    text = source("s275")
    prefix, marker, kernel = text.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    assert old in kernel
    assert not check(prefix + marker + kernel.replace(old, new))["supported"]


def test_function_and_axes_names_are_not_dispatch_keys():
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    kernel = re.sub(r"\bi\b", "row", kernel)
    kernel = re.sub(r"\bj\b", "column", kernel).replace("s1119", "other_kernel")
    assert check(prefix + marker + kernel)["supported"]


def test_description_and_region_must_match_exact_source():
    text = source()
    description = describe_source(text)
    assert not propose(text + "\n", description)["supported"]
    for region in description["regions"]:
        region["region_id"] = "0" * 24
    assert not propose(text, description)["supported"]


def test_generated_intrinsic_names_cannot_be_shadowed_by_kernel_name():
    assert not check(source().replace("s1119(", "_mm256_add_ps("))["supported"]
