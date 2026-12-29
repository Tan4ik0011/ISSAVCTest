import re
from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_fill import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCE = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s2102.cpp"


def source():
    return SOURCE.read_text(encoding="utf-8")


def check(text):
    return propose(text, describe_source(text))


def mutate(old, new):
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    return prefix + marker + kernel.replace(old, new)


def test_distributes_full_fill_then_diagonal_with_original_expressions():
    text = source()
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"]
    (item,) = result["proposals"]
    replacement = item["request"]["replacement"]
    assert replacement.index("for (int j") < replacement.index("for (int i")
    assert replacement.index("aa[j][i] = (real_t)0.;") < replacement.index(
        "aa[i][i] = (real_t)1.;"
    )
    assert item["metadata"]["native_verification_required"]
    candidate = materialize(text, description, item["request"])
    assert candidate.endswith(text[text.rindex("tsvc_observed_scalar") :])
    region = next(
        r for r in description["regions"] if r["region_id"] == item["request"]["region_id"]
    )
    assert candidate.startswith(text[: region["start"]])
    assert candidate.endswith(text[region["end"] :])


def test_recognition_is_structural_and_retains_other_literal_values():
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    kernel = kernel.replace("float s2102(", "float renamed(")
    kernel = re.sub(r"\bi\b", "column", kernel)
    kernel = re.sub(r"\bj\b", "row", kernel)
    kernel = kernel.replace("(real_t)0.;", "(real_t)-0.0f;")
    kernel = kernel.replace("(real_t)1.;", "(real_t)2.5f;")
    result = check(prefix + marker + kernel)
    assert result["supported"]
    replacement = result["proposals"][0]["request"]["replacement"]
    assert "aa[row][column] = (real_t)-0.0f;" in replacement
    assert "aa[column][column] = (real_t)2.5f;" in replacement


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("aa[i][i] =", "aa[i][i+1] ="),
        ("aa[i][i] =", "bb[i][i] ="),
        ("i = 0", "i = 1"),
        ("j = 0", "j = 1"),
        ("i < LEN_2D", "i < 128"),
        ("j < LEN_2D", "j < 128"),
        ("(real_t)0.;", "aa[j][i];"),
        ("(real_t)1.;", "aa[i][i] + 1.;"),
        ("aa[i][i] =", "tsvc_observed_scalar += 1; aa[i][i] ="),
        ("int n,", "real_t (*aa)[256],"),
        ("int n,", "int LEN_2D,"),
        ("for (int i", "aa = bb; for (int i"),
        ("(real_t)0.;", "f(0., 1.);"),
        ("aa[j][i] =", "aa[j][i] +="),
    ],
)
def test_rejects_domain_changes_reads_aliases_and_effects(old, new):
    result = check(mutate(old, new))
    assert not result["supported"]
    assert result["unsupported_reason"]


def test_exact_source_region_and_immutable_context_are_required():
    text = source()
    description = describe_source(text)
    assert not propose(text + "\n", description)["supported"]
    for region in description["regions"]:
        region["region_id"] = "0" * 24
    assert not propose(text, description)["supported"]
    assert not check(mutate("float s2102", "#define LEN_2D 256\nfloat s2102"))["supported"]
    assert not check(text[text.index("float s2102") :])["supported"]
