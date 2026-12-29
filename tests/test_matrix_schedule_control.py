from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_control import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize
from eval.tsvc151.source_patch_tools import validate_request

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


def source(case="s231"):
    return (SOURCES / f"{case}.cpp").read_text(encoding="utf-8")


def proposal(text):
    return propose(text, describe_source(text))


def test_column_recurrence_swaps_headers_and_preserves_expression_and_context():
    text = source()
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"] is True
    item = result["proposals"][0]
    request = item["request"]
    assert validate_request(request, 40) == request
    region = next(
        r for r in description["regions"] if r["region_id"] == request["region_id"]
    )
    replacement = request["replacement"]
    assert replacement.index("for (int j = 1; j < LEN_2D; j++)") < replacement.index(
        "for (int i = 0; i < LEN_2D; ++i)"
    )
    body = "{\n                aa[j][i] = aa[j - 1][i] + bb[j][i];\n            }"
    assert body in replacement
    candidate = materialize(text, description, request)
    assert candidate.startswith(text[: region["start"]])
    assert candidate.endswith(text[region["end"] :])
    assert item["metadata"]["body_bytes_unchanged"] is True
    assert item["metadata"]["native_verification_required"] is True


def test_family_is_not_selected_by_case_name_and_keeps_operator_grouping():
    text = (
        source()
        .replace("float s231(", "float renamed(")
        .replace("aa[j - 1][i] + bb[j][i]", "(aa[j - 1][i] + bb[j][i]) * cc[j][i]")
    )
    result = proposal(text)
    assert result["supported"] is True
    assert (
        "(aa[j - 1][i] + bb[j][i]) * cc[j][i]"
        in result["proposals"][0]["request"]["replacement"]
    )


@pytest.mark.parametrize("case", ["s1119", "s1115"])
def test_symmetric_recurrence_and_independent_transpose_reads_are_supported(case):
    text = source(case)
    result = proposal(text)
    assert result["supported"] is True
    replacement = result["proposals"][0]["request"]["replacement"]
    assert replacement.index("for (int j") < replacement.index("for (int i")
    body_line = next(line for line in text.splitlines() if "aa[i][j] =" in line)
    assert body_line in replacement


@pytest.mark.parametrize("case", ["s235", "s275", "s2233"])
def test_nonperfect_or_guarded_nests_are_explicitly_unsupported(case):
    result = proposal(source(case))
    assert result["supported"] is False
    assert result["proposals"] == []
    assert result["unsupported_reason"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("aa[j - 1][i]", "aa[j - 1][i + 1]"),
        ("aa[j - 1][i]", "aa[j + 1][i - 1]"),
        ("aa[j][i] =", "aa[j][0] ="),
        ("j < LEN_2D", "j < i"),
        ("j < LEN_2D", "j < ++tsvc_n"),
        ("bb[j][i]", "f(bb[j][i], cc[j][i])"),
        ("bb[j][i]", "xx[j]"),
        ("aa[j][i] =", "tsvc_observed_scalar += 1; aa[j][i] ="),
        ("for (int i = 0;", "bb = aa; for (int i = 0;"),
        ("j = 1", "j = 0"),
        ("i < LEN_2D", "i < 257"),
        ("i < LEN_2D", "i < unknown_extent"),
    ],
)
def test_rejects_dependencies_aliases_effects_and_unsafe_bounds(old, new):
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    result = proposal(prefix + marker + kernel.replace(old, new))
    assert result["supported"] is False
    assert result["unsupported_reason"]


def test_rejects_stale_description_and_uncontracted_pointer_parameters():
    text = source()
    stale = describe_source(text)
    assert propose(text + "\n", stale)["supported"] is False
    plain = (
        "void f(float (*aa)[256],float (*bb)[256]){for(int i=0;i<256;++i){"
        "for(int j=1;j<256;++j){aa[j][i]=aa[j-1][i]+bb[j][i];}}}"
    )
    assert proposal(plain)["supported"] is False


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("int n,", "int LEN_2D,"),
        ("int n,", "real_t (*aa)[256],"),
        (
            "for (int i = 0; i < LEN_2D; ++i)",
            "for (int LEN_2D = 0; LEN_2D < 256; ++LEN_2D)",
        ),
        ("float s231(", "#define LEN_2D 128\nfloat s231("),
    ],
)
def test_rejects_shadowed_contract_names_and_kernel_directives(old, new):
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    kernel = kernel.replace(old, new)
    if "int LEN_2D = 0" in kernel:
        kernel = kernel.replace("[i]", "[LEN_2D]")
    result = proposal(prefix + marker + kernel)
    assert result["supported"] is False


@pytest.mark.parametrize(
    "expression", ["aa[i-1][j+1] + bb[i][j]", "aa[i+1][j-1] + bb[i][j]"]
)
def test_rejects_opposing_dependence_directions(expression):
    text = source("s1119").replace("aa[i-1][j] + bb[i][j]", expression)
    text = text.replace("i < LEN_2D", "i < 255").replace(
        "j = 0; j < LEN_2D", "j = 1; j < 255"
    )
    assert proposal(text)["supported"] is False


def test_rectangular_constants_and_region_identity_are_checked():
    text = (
        source()
        .replace("i = 0; i < LEN_2D", "i = 3; i < 17")
        .replace("j = 1; j < LEN_2D", "j = 2; j < 19")
    )
    description = describe_source(text)
    assert propose(text, description)["supported"] is True
    for region in description["regions"]:
        region["region_id"] = "0" * 24
    assert propose(text, description)["supported"] is False
