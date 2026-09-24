void two_passes(
    float* __restrict out,
    float* __restrict temporary,
    const float* __restrict a,
    const float* __restrict b,
    int n,
    float scale) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        temporary[i] = a[i] * scale;
    }
    for (int i = 0; i < n; ++i) {
        out[i] = temporary[i] + b[i];
    }
// EVAL_LOOP_END
}
