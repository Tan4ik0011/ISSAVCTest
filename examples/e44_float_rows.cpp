void householder_rows_float(float* matrix, const float* vector,
                            int rows, int lda, int start, int n, float gamma) {
    for (int row = 0; row < rows; ++row) {
        float* row_data = matrix + row * lda;
        float scalar = 0.0f;
        for (int i = start; i < n; ++i) {
            scalar += row_data[i] * vector[i];
        }
        scalar *= gamma;
        for (int i = start; i < n; ++i) {
            row_data[i] -= scalar * vector[i];
        }
    }
}
