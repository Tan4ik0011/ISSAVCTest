void volatile_write(volatile float* out, const float* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = in[i] * 2.0f;
    }
// EVAL_LOOP_END
}
