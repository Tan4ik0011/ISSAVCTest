extern float transform_value(float value);

void masked_call(float* out, const float* in, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (in[i] > 0.0f) out[i] = transform_value(in[i]);
        else out[i] = 0.0f;
    }
// EVAL_LOOP_END
}
