void unsafe_bounds(double* out, const double* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i <= n; ++i) {
        out[i] = in[i + 1];
    }
// EVAL_LOOP_END
}
