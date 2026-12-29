void invoke(double* out, const double* src, int n) {
    extern double opaque(double);
    for (int i = 0; i < n; ++i) {
        out[i] = opaque(src[i]);
    }
}
