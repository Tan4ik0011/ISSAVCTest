void simple_array_double(double* out, const double* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = 0.5 * in[i] - 3.0;
    }
// EVAL_LOOP_END
}
