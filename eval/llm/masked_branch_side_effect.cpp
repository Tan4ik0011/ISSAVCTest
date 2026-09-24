void masked_branch_side_effect(
    float* out,
    const float* in,
    int* counters,
    int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (in[i] > 0.0f) {
            out[i] = in[i];
            counters[i] += 1;
        } else {
            out[i] = -in[i];
        }
    }
// EVAL_LOOP_END
}
