void select_positive(double* out, const double* a, const double* b, int n) {
    for (int i = 0; i < n; ++i) {
        if (a[i] > 0.0) out[i] = a[i]; else out[i] = b[i];
    }
}
