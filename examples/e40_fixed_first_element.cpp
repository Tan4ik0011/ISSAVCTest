void fixed_first_element(float* a, int n) {
    for (int i = 0; i < n; ++i) {
        a[i] = a[0];
    }
}
