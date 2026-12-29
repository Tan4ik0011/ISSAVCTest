from pathlib import Path

import pytest

from eval.polybench_matrix_candidates import UnsupportedError, propose

ROOT = Path(__file__).resolve().parents[1] / "examples/polybench"


def source(case="2mm"):
    return next(ROOT.rglob(case + ".c")).read_text(encoding="utf-8")


@pytest.mark.parametrize(("case", "count"), [("2mm", 2), ("3mm", 3)])
def test_distributes_initializers_and_keeps_ordered_arithmetic(case, count):
    text = source(case)
    candidate, stages = propose(text)
    assert stages == count
    assert candidate != text
    before, _, rest = text.partition("#pragma scop")
    assert candidate.startswith(before)
    assert candidate.endswith(rest.split("#pragma endscop", 1)[1])
    if case == "2mm":
        assert "tmp[i][j] += alpha * A[i][k] * B[k][j];" in candidate
        assert candidate.index("for (k = 0") < candidate.index("tmp[i][j] +=")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("tmp[i][j] +=", "tmp[i][j+1] +="),
        ("A[i][k]", "tmp[i][k]"),
        ("_PB_NK;", "j;"),
        ("alpha * A[i][k]", "f(A[i][k])"),
        ("SCALAR_VAL(0.0)", "B[k][j]"),
        ("k = 0", "k = j"),
        ("k < _PB_NK", "k <= _PB_NK"),
    ],
)
def test_rejects_cross_cell_dependencies_effects_and_nonrectangular_domains(old, new):
    with pytest.raises(UnsupportedError):
        propose(source().replace(old, new))


@pytest.mark.parametrize("case", ["gemm", "syrk", "trmm", "mvt", "seidel-2d"])
def test_other_loop_shapes_are_explicitly_unsupported(case):
    with pytest.raises(UnsupportedError):
        propose(source(case))


def test_rejects_unknown_base_and_changed_allocation_call_context():
    text = source()
    with pytest.raises(UnsupportedError):
        propose(text.replace("A[i][k]", "alias[i][k]"))
    with pytest.raises(UnsupportedError):
        propose(text.replace("POLYBENCH_ARRAY(A),", "POLYBENCH_ARRAY(tmp),"))
