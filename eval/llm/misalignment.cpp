void misalignment(float* out, const float* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 1; i < n; ++i) {
        out[i] = in[i] * 1.5f + 2.0f;
    }
// EVAL_LOOP_END
}
