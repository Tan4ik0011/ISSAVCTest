void simple_array(float* out, const float* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = 2.0f * in[i] + 1.0f;
    }
// EVAL_LOOP_END
}
