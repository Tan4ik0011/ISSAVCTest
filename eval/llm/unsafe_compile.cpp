void unsafe_compile(float* out, const float* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = in[i];
    }
// EVAL_LOOP_END
}
