void runtime_step(float* out, const float* in, int n, int step) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; i += step) {
        out[i] = in[i] + 1.0f;
    }
// EVAL_LOOP_END
}
