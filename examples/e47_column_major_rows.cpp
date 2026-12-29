void column_major_projection(double* matrix, const double* vector,
                             int rows, int lda, int start, int n, double gamma) {
    for (int row = 0; row < rows; ++row) {
        double dot = 0.0;
        for (int i = start; i < n; ++i) {
            dot += matrix[i * lda + row] * vector[i];
        }
        dot *= gamma;
        for (int i = start; i < n; ++i) {
            matrix[i * lda + row] -= dot * vector[i];
        }
    }
}
