void scale_parameters(int* data, int x, int y, int n) {
    for (int i = 0; i < n; ++i) {
        data[i] = data[i] * (x * y);
    }
}
