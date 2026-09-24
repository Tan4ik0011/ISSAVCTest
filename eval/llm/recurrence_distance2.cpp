void recurrence_distance2(double* values, int n) {
// EVAL_LOOP_BEGIN
    for (int i = 2; i < n; ++i) {
        values[i] = values[i - 2] + values[i];
    }
// EVAL_LOOP_END
}
