void weighted(float* out, const float* a, const float* b, float scale, int n) {
    for (int i = 0; i < n; ++i) {
        out[i] = scale * a[i] + b[i];
    }
}
