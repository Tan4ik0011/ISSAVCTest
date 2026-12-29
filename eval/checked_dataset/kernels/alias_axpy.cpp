void axpy(double* out, const double* a, const double* b, double alpha, int n) {
    for (int i = 0; i < n; ++i) {
        out[i] = a[i] + alpha * b[i];
    }
}
