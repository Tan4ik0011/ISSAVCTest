void stencil(double* __restrict out, const double* __restrict in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 1; i < n - 1; ++i) {
        out[i] = 0.25 * in[i - 1] + 0.5 * in[i] + 0.25 * in[i + 1];
    }
// EVAL_LOOP_END
}
