void shifted(double* out, const double* src, int n) {
    for (int i = 0; i < n; ++i) {
        out[i] = src[i + 1];
    }
}
