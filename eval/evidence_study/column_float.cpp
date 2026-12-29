void column_projection_float(float* matrix, const float* vector,
                             int rows, int lda, int start, int n, float gamma) {
    for (int row = 0; row < rows; ++row) {
        float dot = 0.0f;
        for (int i = start; i < n; ++i) {
            dot += matrix[i * lda + row] * vector[i];
        }
        dot *= gamma;
        for (int i = start; i < n; ++i) {
            matrix[i * lda + row] -= dot * vector[i];
        }
    }
}
