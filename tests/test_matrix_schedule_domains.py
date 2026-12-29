from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_domains import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


def source(case):
    return (SOURCES / f"{case}.cpp").read_text(encoding="utf-8")


def check(text):
    return propose(text, describe_source(text))


@pytest.mark.parametrize("case", ["s275", "s1232"])
def test_new_domain_family_preserves_body_and_original_observation(case):
    text = source(case)
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"]
    request = result["proposals"][0]["request"]
    candidate = materialize(text, description, request)
    body_line = next(
        line.strip() for line in text.splitlines() if "aa[" in line and "=" in line
    )
    assert body_line in candidate
    assert candidate.endswith(text[text.rindex("tsvc_observed_scalar") :])
    # Valid for a renamed kernel: classification is structural, not case dispatch.
    assert check(text.replace(f"float {case}(", "float renamed("))["supported"]


def test_triangular_domain_is_bijective_including_diagonal_and_endpoints():
    result = check(source("s1232"))
    replacement = result["proposals"][0]["request"]["replacement"]
    assert "for (int i = 0; i < 256; ++i)" in replacement
    assert "for (int j = 0; j <= i; ++j)" in replacement
    original = {(i, j) for j in range(256) for i in range(j, 256)}
    transformed = {(i, j) for i in range(256) for j in range(i + 1)}
    assert original == transformed
    assert len(transformed) == 256 * 257 // 2


@pytest.mark.parametrize(
    ("case", "old", "new"),
    [
        ("s275", "aa[0][i] >", "aa[1][i] >"),
        ("s275", "j = 1", "j = 0"),
        ("s275", "aa[0][i] >", "aa[0][i++] >"),
        ("s275", "aa[j-1][i]", "aa[j-1][i+1]"),
        ("s275", "int n,", "int LEN_2D,"),
        ("s275", "aa[0][i] > (real_t)0.", "side_effect()"),
        ("s1232", "i = j", "i = j+1"),
        ("s1232", "i < LEN_2D", "i < 255"),
        ("s1232", "bb[i][j]", "aa[i-1][j]"),
        ("s1232", "cc[i][j]", "aa[j][i]"),
        ("s1232", "int n,", "int LEN_2D,"),
        ("s1232", "aa[i][j] =", "tsvc_observed_scalar += 1; aa[i][j] ="),
    ],
)
def test_rejects_changed_guard_domain_dependencies_and_effects(case, old, new):
    prefix, marker, kernel = source(case).partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    text = prefix + marker + kernel.replace(old, new)
    assert not check(text)["supported"]


def test_rejects_unbound_source_region_and_directives():
    text = source("s1232")
    description = describe_source(text)
    assert not propose(text + "\n", description)["supported"]
    for region in description["regions"]:
        region["region_id"] = "0" * 24
    assert not propose(text, description)["supported"]
    assert not check(text.replace("float s1232", "#define LEN_2D 256\nfloat s1232"))[
        "supported"
    ]
