void scale_bias_float(float* out, const float* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        out[i] = 4.0f * in[i] - 2.0f;
    }
// EVAL_LOOP_END
}
