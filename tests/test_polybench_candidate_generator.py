from Backend.ast.data_flow import DataFlowAnalyzer
from Backend.ast.extractor import LoopIRExtractor
from Backend.analyzer import setup_clang
from Backend.polybench_candidate_generator import lower_ordered_region_source


def _extract(tmp_path, code: str):
    path = tmp_path / "kernel.cpp"
    path.write_text(code, encoding="utf-8")
    setup_clang()
    loop_ir = LoopIRExtractor(path).extract()
    function = loop_ir.functions["kernel"]
    return function, DataFlowAnalyzer(function).analyze()


def test_ordered_lowering_keeps_two_leaf_loops_in_order(tmp_path) -> None:
    code = """void kernel(float* a, float* b, int n) {
  for (int t = 0; t < 2; ++t) {
    for (int i = 0; i < n; ++i) b[i] = a[i] + 1.0f;
    for (int i = 0; i < n; ++i) a[i] = b[i] * 2.0f;
  }
}"""
    function, dfg = _extract(tmp_path, code)
    targets = tuple(item.id for item in function.loops[0].nested)
    candidate = lower_ordered_region_source(
        code, function, dfg, targets, alias_guard=False,
    )

    assert candidate.ordered
    assert candidate.source.count("#pragma omp simd") == 2
    assert candidate.source.index("b[i] =") < candidate.source.index("a[i] =")


def test_invariant_array_accumulator_is_scalarized(tmp_path) -> None:
    code = """void kernel(double a[4][8], double out[4], int row) {
  for (int k = 0; k < 8; ++k) out[row] += a[row][k];
}"""
    function, dfg = _extract(tmp_path, code)
    loop = function.loops[0]
    candidate = lower_ordered_region_source(
        code, function, dfg, (loop.id,), alias_guard=False,
    )

    assert "reduction(+:_issavct_acc)" in candidate.source
    assert "out[row] = _issavct_acc" in candidate.source


def test_split_read_write_assignment_is_scalarized(tmp_path) -> None:
    code = """void kernel(double a[4][8], double out[4], int row) {
  for (int k = 0; k < 8; ++k) out[row] = out[row] + a[row][k];
}"""
    function, dfg = _extract(tmp_path, code)
    loop = function.loops[0]
    candidate = lower_ordered_region_source(
        code, function, dfg, (loop.id,), alias_guard=False,
    )

    assert "reduction(+:_issavct_acc)" in candidate.source
    assert "_issavct_acc += a[row][k]" in candidate.source


def test_alias_guard_exposes_reproducible_fallback_probe(tmp_path) -> None:
    code = """void kernel(float out[16], const float in[16], int n) {
  for (int i = 0; i < n; ++i) out[i] = in[i] + 1.0f;
}"""
    function, dfg = _extract(tmp_path, code)
    loop = function.loops[0]
    candidate = lower_ordered_region_source(
        code, function, dfg, (loop.id,), alias_guard=True,
    )

    assert "defined(ISSAVCT_FORCE_ALIAS_FALLBACK)" in candidate.source
    assert "ISSAVCT_ALIAS_FALLBACK_PATH" in candidate.source


def test_avx2_stencil_uses_intrinsics_runtime_dispatch_and_tail(tmp_path) -> None:
    code = """void kernel(double a[32], double b[32], int n) {
  for (int i = 1; i < n - 1; ++i)
    b[i] = 0.25 * (a[i-1] + a[i] + a[i+1]);
}"""
    function, dfg = _extract(tmp_path, code)
    loop = function.loops[0]
    candidate = lower_ordered_region_source(
        code, function, dfg, (loop.id,), alias_guard=True, backend="avx2",
    )

    assert "__builtin_cpu_supports(\"avx2\")" in candidate.source
    assert "_mm256_loadu_pd(&a[i - 1])" in candidate.source
    assert "_mm256_storeu_pd(&b[i], v_result)" in candidate.source
    assert "for (; i < n - 1; ++i)" in candidate.source
    assert candidate.lowering_backend == "avx2"


def test_avx2_row_dot_has_horizontal_sum_and_scalar_tail(tmp_path) -> None:
    code = """void kernel(double a[8][32], double x[8], double y[32], int row, int n) {
  for (int j = 0; j < n; ++j)
    x[row] = x[row] + a[row][j] * y[j];
}"""
    function, dfg = _extract(tmp_path, code)
    loop = function.loops[0]
    candidate = lower_ordered_region_source(
        code, function, dfg, (loop.id,), alias_guard=True, backend="avx2",
    )

    assert "_mm256_mul_pd(_issavct_va, _issavct_vb)" in candidate.source
    assert "_issavct_lanes_j[4]" in candidate.source
    assert "_issavct_acc += a[row][j] * y[j]" in candidate.source
