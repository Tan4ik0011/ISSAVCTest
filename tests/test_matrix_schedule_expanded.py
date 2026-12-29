from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_expanded import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


def source(case):
    return (SOURCES / f"{case}.cpp").read_text(encoding="utf-8")


def proposal(text):
    return propose(text, describe_source(text))


@pytest.mark.parametrize("case", ["s233", "s2233", "s2275", "s235"])
def test_imperfect_stages_are_distributed_with_each_original_expression(case):
    text = source(case)
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"] is True, result
    item = result["proposals"][0]
    request = item["request"]
    candidate = materialize(text, description, request)
    region = next(
        r for r in description["regions"] if r["region_id"] == request["region_id"]
    )
    assert candidate.startswith(text[: region["start"]])
    assert candidate.endswith(text[region["end"] :])
    for line in region["code"].splitlines():
        if "=" in line and "for " not in line:
            assert line.strip() in request["replacement"]
    assert item["metadata"]["stage_count"] == 2
    assert item["metadata"]["native_verification_required"] is True


def test_each_sibling_stage_is_oriented_separately():
    replacement = proposal(source("s2233"))["proposals"][0]["request"]["replacement"]
    first, second = replacement.split("aa[j][i] =", 1)
    assert first.index("for (int j") < first.index("for (int i")
    assert second.index("for (int i") < second.index("for (int j")


def test_vector_producer_precedes_all_matrix_reads_without_changing_its_arithmetic():
    replacement = proposal(source("s235"))["proposals"][0]["request"]["replacement"]
    assert replacement.index("a[i] += b[i] * c[i];") < replacement.index("for (int j")
    assert "aa[j-1][i] + bb[j][i] * a[i]" in replacement


@pytest.mark.parametrize(
    ("case", "old", "new"),
    [
        ("s2233", "bb[i-1][j] + cc[i][j]", "bb[i-1][j] + aa[i][j]"),
        ("s2233", "cc[j][i]", "bb[j][i]"),
        ("s2233", "bb[i][j] =", "aa[i][j] ="),
        ("s235", "b[i] * c[i]", "b[i-1] * c[i]"),
        ("s235", "a[i];", "a[i-1];"),
        ("s235", "a[i];", "a[j];"),
        ("s2275", "b[i] + c[i] * d[i]", "a[i-1] + c[i] * d[i]"),
        ("s235", "a[i] += b[i] * c[i];", "b = a; a[i] += b[i] * c[i];"),
        ("s235", "b[i] * c[i]", "f(b[i], c[i])"),
        ("s235", "a[i] +=", "xx[i] +="),
        ("s233", "aa[j-1][i]", "aa[j-1][i+1]"),
        ("s233", "j = 1", "j = 0"),
        ("s235", "a[i] += b[i] * c[i];", "tsvc_observed_scalar += b[i];"),
        ("s235", "int n,", "real_t *a,"),
        ("s235", "int n,", "int LEN_2D,"),
    ],
)
def test_rejects_cross_stage_hazards_aliases_bounds_and_effects(case, old, new):
    prefix, marker, kernel = source(case).partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    result = proposal(prefix + marker + kernel.replace(old, new))
    assert result["supported"] is False, result
    assert result["unsupported_reason"]


@pytest.mark.parametrize("case", ["s1115", "s1119", "s231"])
def test_retains_original_perfect_nest_family(case):
    assert proposal(source(case))["supported"] is True


def test_renamed_kernel_and_loop_variables_use_structure_not_case_id():
    prefix, marker, kernel = source("s233").partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    import re

    kernel = kernel.replace("float s233(", "float renamed(")
    kernel = re.sub(r"\bi\b", "column", kernel)
    kernel = re.sub(r"\bj\b", "row", kernel)
    assert proposal(prefix + marker + kernel)["supported"] is True


def test_rejects_stale_source_description_and_region_identity():
    text = source("s235")
    description = describe_source(text)
    assert propose(text + "\n", description)["supported"] is False
    for region in description["regions"]:
        region["region_id"] = "0" * 24
    assert propose(text, description)["supported"] is False
