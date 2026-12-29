import pytest

from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor
from Backend.verification.ast_compare import ASTComparator


def extract(tmp_path, name, outputs):
    setup_clang()
    path = tmp_path / name
    body = "\n".join(
        f"for (int i=0; i<n; ++i) {{ {dst}[i] += {src}[i]; }}"
        for dst, src in outputs
    )
    path.write_text(
        f"void kernel(int *x, int *y, int *a, int *b, int n) {{\n{body}\n}}",
        encoding="utf-8",
    )
    return LoopIRExtractor(path).extract().functions["kernel"]


def test_reordered_loops_with_same_counter(tmp_path):
    blocks = [("x", "a"), ("y", "b")]
    old = extract(tmp_path, "old.cpp", blocks)
    new = extract(tmp_path, "new.cpp", reversed(blocks))
    result = ASTComparator().compare(old, new)
    assert result.equivalent
    assert not result.diffs


@pytest.mark.parametrize(("old_count", "new_count"), [(2, 2), (1, 2), (2, 1)])
def test_shared_destination_reports_ambiguity(tmp_path, old_count, new_count):
    blocks = [("x", "a"), ("x", "b")]
    old = extract(tmp_path, "old.cpp", blocks[:old_count])
    new = extract(tmp_path, "new.cpp", list(reversed(blocks))[:new_count])
    result = ASTComparator().compare(old, new)
    assert not result.equivalent
    for loop in old.loops:
        assert any(
            diff.path == loop.id and diff.property_name == "loop_match_ambiguous"
            for diff in result.diffs
        )
