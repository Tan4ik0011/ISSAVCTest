void fixed_midpoint(float* a, const float* b, int n) {
    for (int i = 0; i < n; ++i) {
        a[i] = a[n/2] + b[i];
    }
}
