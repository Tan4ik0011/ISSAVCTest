from pathlib import Path

import pytest

from eval.tsvc151.matrix_schedule_search_v4 import propose
from eval.tsvc151.repair_patch_native import describe_source
from eval.tsvc151.source_patch_native import materialize

SOURCE = (Path(__file__).resolve().parents[1] / "eval/tsvc151/sources/s141.cpp").read_text(
    encoding="utf-8"
)


def generated(source):
    desc = describe_source(source)
    return [
        materialize(source, desc, item["request"])
        for item in propose(source, desc)["proposals"]
        if item["metadata"]["family"] == "packed_triangular_induction"
    ]


def test_packed_triangle_reorders_unique_cells_for_contiguous_access():
    (candidate,) = generated(SOURCE)
    assert "for (int j = 0; j < LEN_2D; ++j)" in candidate
    assert "for (int i = 0; i <= j; ++i)" in candidate
    assert "k = j * (j + 1) / 2 + i;" in candidate
    assert "flat_2d_array[k] += bb[j][i];" in candidate
    visited = {}
    for i in range(256):
        k = (i + 1) * ((i + 1) - 1) // 2 + (i + 1) - 1
        for j in range(i, 256):
            assert k not in visited
            visited[k] = (j, i)
            k += j + 1
    assert visited == {
        j * (j + 1) // 2 + i: (j, i) for j in range(256) for i in range(j + 1)
    }


def test_works_for_equivalent_seed_and_different_matrix_and_function():
    source = SOURCE.replace("float s141(", "float other(").replace(
        "+= bb[j][i]", "+= tt[j][i]"
    )
    source = source.replace("(i+1) * ((i+1) - 1) / 2 + (i+1)-1", "i*(i+1)/2+i")
    assert len(generated(source)) == 1


def test_nonzero_subdomain_different_extent_and_operator():
    prefix, boundary, kernel = SOURCE.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    kernel = kernel.replace("i = 0;", "i = 3;").replace("LEN_2D", "23")
    kernel = kernel.replace("(i+1) * ((i+1) - 1) / 2 + (i+1)-1", "(i*i+3*i)/2")
    kernel = kernel.replace("j+1;", "1+j;").replace("+= bb[j][i]", "*= tt[j][i]")
    (candidate,) = generated(prefix + boundary + kernel)
    assert "for (int j = 3; j < 23; ++j)" in candidate
    assert "for (int i = 3; i <= j; ++i)" in candidate
    assert "flat_2d_array[k] *= tt[j][i];" in candidate


@pytest.mark.parametrize(
    ("delta", "start", "columns", "rows"), [(2, 0, 7, 25), (1, 4, 30, 11), (-1, 3, 12, 17)]
)
def test_shifted_rectangular_limits_and_expression(delta, start, columns, rows):
    prefix, boundary, kernel = SOURCE.partition("// ISAC_TSVC_KERNEL_BEGIN\n")
    kernel = kernel.replace("i = 0; i < LEN_2D", f"i = {start}; i < {columns}")
    sign = "+" if delta >= 0 else "-"
    lo = f"i {sign} {abs(delta)}"
    kernel = kernel.replace("j = i; j < LEN_2D", f"j = {lo}; j < {rows}")
    kernel = kernel.replace("(i+1) * ((i+1) - 1) / 2 + (i+1)-1", f"({lo})*(({lo})+1)/2+i")
    kernel = kernel.replace("+= bb[j][i]", "= aa[j][i] * 0.5f + cc[j][i]")
    (candidate,) = generated(prefix + boundary + kernel)
    assert f"for (int j = {start + delta}; j < {rows}; ++j)" in candidate
    bound = f"i <= j {'-' if delta > 0 else '+'} {abs(delta)}"
    if rows - delta > columns:
        bound += f" && i < {columns}"
    assert f"for (int i = {start}; {bound}; ++i)" in candidate
    assert "= aa[j][i] * 0.5f + cc[j][i];" in candidate


@pytest.mark.parametrize(
    "expression",
    [
        "bb[j][i]++",
        "bb[j][i] + flat_2d_array[k-1]",
        "f(bb[j][i], 2.f)",
        "bb[j][i] + aa[i+1][j]",
        "bb[j][i] + __LINE__",
    ],
)
def test_rejects_unknown_effects_and_unproved_indices(expression):
    assert not generated(SOURCE.replace("bb[j][i]", expression))


def test_running_column_seed_and_scoped_address():
    seed = "(i+1) * ((i+1) - 1) / 2 + (i+1)-1"
    src = SOURCE.replace("int k;", "int first = 0;\nconst float factor = 0.75f;")
    src = src.replace("k = " + seed, "int k = first")
    src = src.replace(
        "k += j+1;\n            }", "k += j+1;\n            }\n            first += 2+i;"
    )
    src = src.replace("bb[j][i];", "bb[j][i] * factor + aa[j][i];")
    (candidate,) = generated(src)
    assert "int k = j * (j + 1) / 2 + i;" in candidate
    assert "flat_2d_array[k] += bb[j][i] * factor + aa[j][i];" in candidate
    assert not generated(src.replace("first += 2+i", "first += 2+i+i/97"))
    assert not generated(
        src.replace("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = first;")
    )


def test_negative_shift_with_out_of_bounds_first_row_is_rejected():
    src = SOURCE.replace("i = 0; i < LEN_2D", "i = 1; i < LEN_2D").replace(
        "int j = i;", "int j = i-2;"
    )
    src = src.replace("(i+1) * ((i+1) - 1) / 2 + (i+1)-1", "(i-2)*(i-1)/2+i")
    assert not generated(src)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("k += j+1", "k += j+2"),
        ("(i+1)-1;", "(i+1);"),
        ("int j = i;", "int j = 0;"),
        ("bb[j][i]", "bb[i][j]"),
        ("bb[j][i]", "flat_2d_array[k-1]"),
        ("flat_2d_array[k]", "flat_2d_array[k+1]"),
        ("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = k;"),
        ("tsvc_observed_scalar = 0.;", "tsvc_observed_scalar = __LINE__;"),
        ("return 0.;", "return __LINE__;"),
        ("int n, void* arg_info", "int n, real_t *flat_2d_array"),
        ("int k;", "volatile int k;"),
        ("j < LEN_2D", "j < 257"),
        ("(i+1)-1;", "(i+1)-1+i/137;"),
        ("(i+1)-1;", "(i+1)-1+(2147483647+i)-2147483647-i;"),
    ],
)
def test_refuses_changed_recurrences_observable_counter_and_aliasing(before, after):
    assert not generated(SOURCE.replace(before, after))
