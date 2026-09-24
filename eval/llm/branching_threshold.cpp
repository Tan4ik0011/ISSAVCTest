void branching_threshold(float* __restrict out,
                         const float* __restrict in,
                         int n,
                         float threshold) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (in[i] > threshold) out[i] = in[i] * 2.0f;
        else out[i] = in[i] - 1.0f;
    }
// EVAL_LOOP_END
}
