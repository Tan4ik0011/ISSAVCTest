import re
from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_repeated import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCE = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s256.cpp"


def source():
    return SOURCE.read_text(encoding="utf-8")


def change(old, new):
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    return prefix + marker + kernel.replace(old, new)


def proposal(text):
    return propose(text, describe_source(text))


def test_hoists_one_identical_chain_then_orients_matrix_cells_without_altering_math():
    text = source()
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"], result
    (item,) = result["proposals"]
    replacement = item["request"]["replacement"]
    assert replacement.count("a[j] = (real_t)1.0 - a[j - 1];") == 1
    assert "aa[j][i] = a[j] + bb[j][i]*d[j];" in replacement
    chain, matrix = replacement.split("a[j] = (real_t)1.0 - a[j - 1];", 1)
    assert "for (int i" not in chain
    assert matrix.index("for (int j") < matrix.index("for (int i")
    candidate = materialize(text, description, item["request"])
    assert candidate.endswith(text[text.rindex("tsvc_observed_scalar") :])
    assert item["metadata"]["unchanged_seed_index"] == 0
    assert item["metadata"]["native_verification_required"] is True


def test_is_generic_for_renamed_kernel_indices_and_vector_base():
    prefix, marker, kernel = source().partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    kernel = kernel.replace("float s256(", "float renamed(")
    kernel = re.sub(r"\bi\b", "column", kernel)
    kernel = re.sub(r"\bj\b", "row", kernel)
    kernel = re.sub(r"\ba\b", "e", kernel)
    assert proposal(prefix + marker + kernel)["supported"]


def test_accepts_unchanged_readonly_producer_input_and_current_cell_consumer_read():
    text = change("1.0 - a[j - 1]", "1.0 - a[j - 1] + d[j]")
    text = text.replace("a[j] + bb[j][i]*d[j]", "aa[j][i] + a[j] + bb[j][i]*d[j]")
    result = proposal(text)
    assert result["supported"]
    assert "1.0 - a[j - 1] + d[j]" in result["proposals"][0]["request"]["replacement"]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("a[j - 1]", "a[j]"),
        ("a[j - 1]", "a[j + 1]"),
        ("a[j - 1]", "a[i]"),
        ("a[j - 1]", "aa[j-1][i]"),
        ("a[j] =", "a[j] +="),
        ("a[j] =", "a[0] ="),
        ("a[j] =", "a[j-1] ="),
        ("a[j] + bb", "a[j-1] + bb"),
        ("bb[j][i]", "aa[j-1][i]"),
        ("d[j]", "d[i]"),
        ("j = 1", "j = 0"),
        ("i < LEN_2D", "i < 0"),
        ("i < LEN_2D", "i < 257"),
        ("j < LEN_2D", "j < i"),
        ("1.0 - a[j - 1]", "f(a[j - 1], 1.)"),
        ("a[j] =", "a = d; a[j] ="),
        ("aa[j][i] =", "d[j] ="),
        ("aa[j][i] =", "tsvc_observed_scalar += 1.; aa[j][i] ="),
        ("int n,", "int LEN_2D,"),
        ("int n,", "real_t *a,"),
        ("float s256(", "#define LEN_2D 128\nfloat s256("),
    ],
)
def test_rejects_noninvariant_seed_dependencies_aliasing_effects_and_bounds(old, new):
    result = proposal(change(old, new))
    assert not result["supported"], result
    assert result["unsupported_reason"]


def test_nonzero_subrange_has_unchanged_predecessor_seed_and_nonempty_outer_range():
    text = change("j = 1; j < LEN_2D", "j = 3; j < 19")
    text = text.replace("i = 0; i < LEN_2D", "i = 4; i < 17")
    result = proposal(text)
    assert result["supported"]
    assert result["proposals"][0]["metadata"]["unchanged_seed_index"] == 2


def test_rejects_stale_description_and_region_identity():
    text = source()
    description = describe_source(text)
    assert not propose(text + "\n", description)["supported"]
    for region in description["regions"]:
        region["region_id"] = "0" * 24
    assert not propose(text, description)["supported"]
