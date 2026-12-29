// The complete dot supplies one coefficient for a separate write interval.
void partial_projection(double* matrix, const double* vector,
                        int rows, int lda, int start, int n, double gamma,
                        int write_first, int write_last) {
    for (int row = 0; row < rows; ++row) {
        double dot = 0.0;
        for (int i = start; i < n; ++i) {
            dot += matrix[row * lda + i] * vector[i];
        }
        dot *= gamma;
        for (int i = write_first; i < write_last; ++i) {
            matrix[row * lda + i] -= dot * vector[i];
        }
    }
}
