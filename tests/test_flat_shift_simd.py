from pathlib import Path

import pytest

from eval.tsvc151.flat_shift_simd import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCES = Path(__file__).resolve().parents[1] / "eval/tsvc151/sources"


def source(case="s421"):
    return (SOURCES / (case + ".cpp")).read_text(encoding="utf-8")


def change(text, old, new):
    prefix, marker, kernel = text.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    assert old in kernel
    return prefix + marker + kernel.replace(old, new)


def check(text):
    return propose(text, describe_source(text))


@pytest.mark.parametrize(
    ("case", "write", "read"),
    [("s421", 0, 1), ("s422", 4, 8), ("s423", 1, 64), ("s424", 64, 0)],
)
def test_source_derived_alias_offsets_and_dependence_bound(case, write, read):
    text = source(case)
    description = describe_source(text)
    result = propose(text, description)
    assert result["supported"], result
    item = result["proposals"][0]
    meta = item["metadata"]
    assert (meta["flat_write_offset"], meta["flat_read_offset"]) == (write, read)
    assert meta["forward_dependence_distance"] == write - read
    assert meta["simd_width"] == 8
    request = item["request"]
    assert request["headers"] == ["immintrin.h"]
    replacement = request["replacement"]
    assert replacement.index("_mm256_loadu_ps") < replacement.index("_mm256_storeu_ps")
    assert replacement.count("_mm256_loadu_ps") == 2
    assert "_mm256_add_ps" in replacement
    assert "fmadd" not in replacement
    loop = next(r for r in description["regions"] if r["region_id"] == request["region_id"])
    candidate = materialize(text, description, request)
    # Outside the loop, pointer assignments, declarations and observations are exact.
    without_header = candidate.removeprefix("#include <immintrin.h>\n")
    assert without_header.encode()[: loop["start"]] == text.encode()[: loop["start"]]
    assert without_header.endswith(text.encode()[loop["end"] :].decode())
    assert "for (;" in replacement and "++i)" in replacement


@pytest.mark.parametrize("distance", range(1, 8))
def test_rejects_forward_dependencies_shorter_than_eight_lanes(distance):
    text = change(source("s424"), "vl = 63", f"vl = {distance - 1}")
    result = check(text)
    assert not result["supported"]
    assert "distance" in result["unsupported_reason"]


@pytest.mark.parametrize("distance", [8, 9, 16, 64, 128])
def test_width_boundary_and_larger_dependences_are_derived(distance):
    text = change(source("s424"), "vl = 63", f"vl = {distance - 1}")
    result = check(text)
    assert result["supported"], result
    assert result["proposals"][0]["metadata"]["forward_dependence_distance"] == distance


def test_same_element_update_and_reversed_float_operands():
    text = change(source(), "yy[i+1] + a[i]", "a[i] + yy[i]")
    result = check(text)
    assert result["supported"], result
    item = result["proposals"][0]
    assert item["metadata"]["forward_dependence_distance"] == 0
    replacement = item["request"]["replacement"]
    assert replacement.index("_mm256_loadu_ps(&a[") < replacement.index(
        "_mm256_loadu_ps(&flat_2d_array["
    )
    assert "xx[i] = a[i] + yy[i];" in replacement  # exact original scalar tail


def test_alias_binding_is_a_snapshot_not_a_recursive_name_lookup():
    text = change(source(), "yy = xx;", "yy = xx;\nxx = flat_2d_array + 16;")
    result = check(text)
    assert result["supported"], result
    meta = result["proposals"][0]["metadata"]
    assert (meta["flat_write_offset"], meta["flat_read_offset"]) == (16, 1)


@pytest.mark.parametrize(
    ("case", "old", "new"),
    [
        ("s421", "xx = flat_2d_array;", "xx = flat_2d_array - 1;"),
        ("s421", "xx = flat_2d_array;", "xx = flat_2d_array + 65537;"),
        ("s421", "xx = flat_2d_array;", "xx = flat_2d_array + 70000 - 70000;"),
        ("s422", "flat_2d_array + 4", "flat_2d_array + 40000"),
        ("s423", "vl = 64", "vl = -1"),
        ("s421", "a[i]", "a[i+1]"),
        ("s421", "yy[i+1]", "yy[i-1]"),
        ("s421", "xx[i]", "x[i]"),
        ("s421", "yy[i+1] + a[i]", "yy[i+1] * a[i]"),
        ("s421", "yy[i+1] + a[i]", "yy[i+1] + a[i] + b[i]"),
        ("s421", "yy[i+1] + a[i]", "yy[i+1] + xx[i]"),
        ("s421", "yy = xx;", ""),
        ("s421", "yy = xx;", "yy = a;"),
        ("s421", "yy = xx;", "if (n > 1) yy = xx;"),
        ("s421", "n - 1", "n + 1"),
        ("s421", "n - 1", "32000"),
        ("s421", "i = 0", "i = 1"),
        ("s421", "i++", "i += 2"),
        ("s421", "xx[i] =", "if (a[i] > 0) xx[i] ="),
        ("s421", "xx[i] = yy[i+1] + a[i];", "xx[i] = yy[i+1] + a[i]; yy = xx;"),
        ("s421", "tsvc_observed_scalar = 1.;", "tsvc_observed_scalar = xx[0];"),
        ("s421", "int n,", "unsigned n,"),
        ("s423", "int vl = 64;", "volatile int vl = 64;"),
        ("s423", "int vl = 64;", "int vl = n;"),
        ("s423", "int vl = 64;", "int vl = 64; vl = 65;"),
        ("s421", "xx = flat_2d_array;", "real_t* xx = flat_2d_array;"),
    ],
)
def test_rejects_unproved_effects_bounds_signatures_and_aliases(case, old, new):
    assert not check(change(source(case), old, new))["supported"]


def test_no_case_or_loop_identifier_dispatch_and_stale_region_rejected():
    text = change(source("s423"), "float s423(", "float arbitrary_name(")
    text = change(text, "int i", "int lane")
    # Replace all remaining index identifiers, only in this kernel.
    prefix, marker, kernel = text.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    import re

    text = prefix + marker + re.sub(r"\bi\b", "lane", kernel)
    description = describe_source(text)
    assert propose(text, description)["supported"]
    assert not propose(text + "\n", description)["supported"]
    region = next(r for r in description["regions"] if r["kind"] == "FOR_STMT")
    region["region_id"] = "0" * 24
    assert not propose(text, description)["supported"]


def test_named_independent_vector_is_general_but_must_be_global():
    text = change(source(), "a[i]", "e[i]")
    assert check(text)["supported"]
    text = change(
        text, "xx = flat_2d_array;", "real_t* e = flat_2d_array;\nxx = flat_2d_array;"
    )
    assert not check(text)["supported"]


def test_size_reference_must_not_resolve_to_loop_shadow():
    text = change(
        source(), "for (int i = 0; i < n - 1; i++)", "for (int n = 0; n < n - 1; n++)"
    )
    text = change(text, "xx[i] = yy[i+1] + a[i]", "xx[n] = yy[n+1] + a[n]")
    assert not check(text)["supported"]


@pytest.mark.parametrize(
    "name", ["_mm256_add_ps", "_mm256_loadu_ps", "_mm256_storeu_ps", "__m256"]
)
def test_rejects_source_declarations_that_would_shadow_emitted_simd_names(name):
    text = change(source(), "xx = flat_2d_array;", f"int {name} = 1;\nxx = flat_2d_array;")
    assert not check(text)["supported"]
