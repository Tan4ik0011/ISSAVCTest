void gather_runtime(float* __restrict out,
                    const float* __restrict in,
                    int n,
                    int stride) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = in[stride * i];
    }
// EVAL_LOOP_END
}
