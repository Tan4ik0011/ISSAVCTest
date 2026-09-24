int early_exit(const float* in, int n, float limit) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        if (in[i] > limit) return i;
    }
// EVAL_LOOP_END
    return -1;
}
