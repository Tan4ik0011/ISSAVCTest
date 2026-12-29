void householder_rows(double* matrix, const double* vector,
                      int rows, int lda, int start, int n, double gamma) {
    for (int row = 0; row < rows; ++row) {
        double scalar = 0.0;
        for (int i = start; i < n; ++i) {
            scalar += matrix[row * lda + i] * vector[i];
        }
        scalar *= gamma;
        for (int i = start; i < n; ++i) {
            matrix[row * lda + i] -= scalar * vector[i];
        }
    }
}
