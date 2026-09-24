void aliasing(double* a, double* b, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        a[i] = b[i] + 1.0;
    }
// EVAL_LOOP_END
}
