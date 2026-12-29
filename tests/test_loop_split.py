import pytest

from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor
from Backend.verification.ast_compare import ASTComparator

HEADER = (
    "float mul(float, float);\n"
    "void kernel(int n, float *a, float *b, float *c, float *d, float *e, int t) {\n"
)
HELPER = "float mul(float x, float y) { return x * y; }"


def loop(var, updates):
    return (
        f"for (int i = 0; i < n; ++i) {{\nif (e[i] >= t) {{\n{updates}\n}}\n}}\n"
        .replace("int i", f"int {var}").replace("i <", f"{var} <")
        .replace("++i", f"++{var}").replace("[i]", f"[{var}]")
    )


A = "a[i] += c[i] * d[i];"
B = "b[i] += c[i] * c[i];"
FUSED = loop("i", A + "\n" + B)
SPLIT = loop("j", B) + loop("i", A)


def compare(tmp_path, candidate, helper="", original=FUSED):
    setup_clang()

    def extract(name, body):
        path = tmp_path / name
        path.write_text(HEADER + body + "}", encoding="utf-8")
        return LoopIRExtractor(path).extract().functions["kernel"]

    return ASTComparator().compare(
        extract("original.cpp", original), extract("edited.cpp", candidate),
        helper_definitions=helper,
    )


def test_split_matches_updates(tmp_path):
    result = compare(tmp_path, SPLIT.replace("c[i] * d[i]", "mul(c[i], d[i])"), HELPER)
    split, = result.loop_splits
    assert set(split.updates) == {"a", "b"}
    assert len(set(split.updates.values())) == 2


@pytest.mark.parametrize("candidate,helper", [
    (SPLIT.replace("e[j] >= t", "e[j] > t"), ""),
    (SPLIT.replace("c[j] * c[j]", "c[j] * d[j]"), ""),
    (SPLIT.replace("c[i] * d[i]", "mul(c[i], d[i])"), ""),
    (SPLIT.replace("c[i] * d[i]", "mul(c[i], d[i])"), HELPER.replace("*", "+")),
    (SPLIT.replace("j < n", "j < n - 1"), ""),
    (SPLIT + loop("k", B), ""),
])
def test_split_abstains(tmp_path, candidate, helper):
    result = compare(tmp_path, candidate, helper)
    assert not result.loop_splits
    assert not result.equivalent


@pytest.mark.parametrize("offset,reverse,expected", [
    ("+1", False, "violated"), ("+1", True, "preserved"),
    ("", False, "preserved"), ("", True, "violated"),
])
def test_update_order_uses_read_offset(tmp_path, offset, reverse, expected):
    def sweep(body):
        return f"for (int i=0; i<n-1; i++) {{\n{body}\n}}\n"

    updates = ["d[i] *= c[i];", f"e[i] += d[i{offset}] * b[i];"]
    original = sweep("\n".join(updates))
    if reverse:
        updates.reverse()
    edited = "".join(sweep(update) for update in updates)
    result = compare(tmp_path, edited, original=original)
    split, = result.loop_splits
    assert split.order_analysis["status"] == expected
    assert not result.equivalent


def test_split_guard_reads_modified_array(tmp_path):
    original = FUSED.replace("e[i] >= t", "a[i] >= t")
    candidate = (loop("i", A) + loop("j", B)).replace("e[j] >= t", "a[j] >= t").replace(
        "e[i] >= t", "a[i] >= t",
    )
    result = compare(tmp_path, candidate, original=original)
    assert all(s.order_analysis["status"] != "preserved" for s in result.loop_splits)
