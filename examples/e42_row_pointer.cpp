// The same row dot/update kernel with local bounds and a row pointer.
void householder_rows(double* matrix, const double* vector,
                      int rows, int lda, int start, int n, double gamma) {
    const int first = start, last = n;
    const int row_count = rows;
    for (int row = 0; row < row_count; ++row) {
        const int offset = lda * row;
        double* row_data = &matrix[offset];
        double scalar = 0.0;
        for (int i = first; i < last; ++i) {
            scalar = scalar + vector[i] * row_data[i];
        }
        scalar = gamma * scalar;
        for (int i = first; i < last; ++i) {
            row_data[i] = matrix[i + offset] - vector[i] * scalar;
        }
    }
}
