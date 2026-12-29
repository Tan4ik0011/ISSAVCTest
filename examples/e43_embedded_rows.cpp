void householder_phase(double* matrix, const double* vector,
                       int rows, int lda, int start, int n, double gamma) {
    const int first = start, last = n;
    for (int row = 0; row < rows; ++row) {
        for (int i = first; i < last; ++i) {
            matrix[row * lda + i] *= 0.5;
        }
    }
    for (int row = 0; row < rows; ++row) {
        double* row_data = matrix + row * lda;
        double scalar = 0.0;
        for (int i = first; i < last; ++i) {
            scalar += row_data[i] * vector[i];
        }
        scalar *= gamma;
        for (int i = first; i < last; ++i) {
            row_data[i] -= scalar * vector[i];
        }
    }
    for (int row = 0; row < rows; ++row) {
        for (int i = first; i < last; ++i) {
            matrix[i + lda * row] += 0.001 * vector[i];
        }
    }
    return;
}
