void unsafe_fusion(float* a, float* temporary, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        temporary[i] = a[i] + 1.0f;
    }
    for (int i = 0; i + 1 < n; ++i) {
        a[i] = temporary[i + 1] * 2.0f;
    }
// EVAL_LOOP_END
}
