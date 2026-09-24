double reverse_dot(const double* r, const double* y, int k) {
    double sum = 0.0;
// EVAL_LOOP_BEGIN
    for (int i = 0; i < k; ++i) {
        sum += r[k - i - 1] * y[i];
    }
// EVAL_LOOP_END
    return sum;
}
