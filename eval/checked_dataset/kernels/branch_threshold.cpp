void choose_small(float* out, const float* a, const float* b, int n) {
    for (int i = 0; i < n; ++i) {
        if (a[i] <= b[i]) out[i] = a[i]; else out[i] = b[i];
    }
}
