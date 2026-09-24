void masked_branch_division(
    float* out,
    const float* in,
    int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (in[i] != 0.0f) {
            out[i] = 1.0f / in[i];
        } else {
            out[i] = 0.0f;
        }
    }
// EVAL_LOOP_END
}
