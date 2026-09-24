void gather_stride4(float* __restrict out,
                    const float* __restrict in,
                    int n,
                    float scale) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = in[4 * i] * scale + 1.0f;
    }
// EVAL_LOOP_END
}
