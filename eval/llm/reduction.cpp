double reduction(const double* data, int n) {
    double sum = 0.0;
// EVAL_LOOP_BEGIN
    for (int i = 0; i < n; ++i) {
        sum += data[i];
    }
// EVAL_LOOP_END
    return sum;
}
