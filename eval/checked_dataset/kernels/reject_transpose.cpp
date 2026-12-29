void transpose(double* out, const double* src, int n) {
    for (int i = 0; i < n; ++i) {
        for (int j = 0; j < n; ++j) {
            out[i * n + j] = src[j * n + i];
        }
    }
}
