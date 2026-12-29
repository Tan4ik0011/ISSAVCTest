double sum_values(const double* src, int n) {
    double sum = 0.0;
    for (int i = 0; i < n; ++i) {
        sum += src[i];
    }
    return sum;
}
