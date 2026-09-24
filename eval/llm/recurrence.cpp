void recurrence(double* values, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 1; i < n; ++i) {
        values[i] = values[i - 1] * 0.5 + values[i];
    }
// EVAL_LOOP_END
}
