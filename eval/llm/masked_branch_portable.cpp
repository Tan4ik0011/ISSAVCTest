void masked_branch_portable(
    double* __restrict out,
    const double* __restrict in,
    int n,
    double threshold,
    double bias) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (in[i] <= threshold) {
            out[i] = in[i] * 2.0;
        } else {
            out[i] = in[i] + bias;
        }
    }
// EVAL_LOOP_END
}
