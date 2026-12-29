import pytest

from Backend.candidate_patch import function_contract
from Backend.tsvc_context import ROOT
from eval.tsvc151.matrix_family_tiles import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize


def source(case="s1115"):
    return (ROOT / f"eval/tsvc151/sources/{case}.cpp").read_text(encoding="utf-8")


def check(text):
    return propose(text, describe_source(text))


def test_rectangular_tiles_and_staging_keep_rhs_and_bound_temporary():
    text = source()
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"], result
    assert len(result["proposals"]) == 4
    for item in result["proposals"]:
        code = materialize(text, description, item["request"])
        _, function, _ = function_contract(code)
        assert function.spelling == "s1115"
        assert "tsvc_observed_scalar = 0.;" in code
        assert "return 0.;" in code
        if item["metadata"]["transpose_staging"]:
            assert item["metadata"]["temporary_bytes"] == 1024
            assert "= cc[j][i];" in code
            assert "aa[i][j] = aa[i][j]*" in code
            assert "+ bb[i][j];" in code
        else:
            assert "aa[i][j] = aa[i][j]*cc[j][i] + bb[i][j];" in code


def test_triangular_tiles_have_original_domain_and_no_staging():
    text = source("s1232")
    result = check(text)
    assert result["supported"], result
    assert len(result["proposals"]) == 3
    for item in result["proposals"]:
        assert item["metadata"]["triangular"]
        assert not item["metadata"]["transpose_staging"]
        replacement = item["request"]["replacement"]
        assert "&& j <= i" in replacement
        assert "aa[i][j] = bb[i][j] + cc[i][j];" in replacement


@pytest.mark.parametrize("upper", ["LEN_2D", "17"])
def test_strict_lower_triangle_can_read_disjoint_upper_triangle(upper):
    text = source("s114").replace("i < LEN_2D", f"i < {upper}")
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"], result
    assert len(result["proposals"]) == 4
    for item in result["proposals"]:
        code = materialize(text, description, item["request"])
        tu, function, _ = function_contract(code)
        assert function.spelling == "s114"
        # On Windows, the host STL can report diagnostics outside the kernel.
        assert not any(
            diagnostic.severity >= 3
            and diagnostic.location.file
            and diagnostic.location.file.name == function.location.file.name
            and diagnostic.location.offset >= function.extent.start.offset
            for diagnostic in tu.diagnostics
        )
        assert item["metadata"]["strict_lower_triangle"]
        extent = 256 if upper == "LEN_2D" else 17
        assert item["metadata"]["row_bounds"] == [0, extent]
        assert item["metadata"]["column_bounds"] == [0, extent]
        replacement = item["request"]["replacement"]
        # Both alternatives use an exclusive i bound for the j loop.
        assert " < i ? " in replacement
        if item["metadata"]["transpose_staging"]:
            assert item["metadata"]["staged_matrix"] == "aa"
            assert item["metadata"]["temporary_bytes"] == 1024
            assert "j + 1 > " in replacement
            assert " = aa[j][i];" in replacement
            assert "aa[i][j] = aa[j][i]" not in replacement
        else:
            assert "aa[i][j] = aa[j][i] + bb[i][j];" in replacement


@pytest.mark.parametrize(
    "old,new",
    [
        ("j < i", "j <= i"),
        ("j < i", "j < LEN_2D"),
        ("j = 0", "j = 1"),
        ("i < LEN_2D", "i < 021"),
        ("aa[j][i] +", "aa[j][i-1] +"),
        ("aa[i][j] =", "aa[j][i] ="),
    ],
)
def test_strict_lower_transpose_rejects_unproved_shapes(old, new):
    assert not check(source("s114").replace(old, new))["supported"]


@pytest.mark.parametrize("upper", [17, 31, 127, 255])
def test_nonmultiple_rectangular_extents_are_clipped(upper):
    text = source().replace("i < LEN_2D", f"i < {upper}")
    result = check(text)
    assert result["supported"], result
    for item in result["proposals"]:
        assert item["metadata"]["row_bounds"] == [0, upper]
        assert f": {upper};" in item["request"]["replacement"]


def test_function_and_axes_renaming_do_not_select_transformation():
    text = source().replace("float s1115(", "float unrelated(")
    prefix, marker, body = text.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    import re

    body = re.sub(r"\bi\b", "row", body)
    body = re.sub(r"\bj\b", "col", body)
    result = check(prefix + marker + body)
    assert result["supported"], result
    assert result["proposals"][0]["metadata"]["family"] == "independent_cell_tiles"


@pytest.mark.parametrize(
    "replacement",
    [
        "aa[j][i]",
        "aa[i-1][j]",
        "aa[i][j-1]",
        "aa[i][j+1]",
    ],
)
def test_rejects_cross_cell_output_reads(replacement):
    text = source().replace("aa[i][j]*cc", replacement + "*cc")
    assert not check(text)["supported"]


def test_stale_and_forged_regions_are_rejected():
    text = source()
    description = describe_source(text)
    assert not propose(text + "\n", description)["supported"]
    for region in description["regions"]:
        region["region_id"] = "forged"
    assert not propose(text, description)["supported"]


@pytest.mark.parametrize(
    "old,new",
    [
        ("cc[j][i]", "f(cc[j][i], 1.f)"),
        ("cc[j][i]", "flat_2d_array[i]"),
        ("i < LEN_2D", "i < 257"),
        ("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = aa[0][0];"),
    ],
)
def test_rejects_unsupported_effects_accesses_and_bounds(old, new):
    assert not check(source().replace(old, new))["supported"]
