void pointer_row_projection(double** matrix, const double* vector,
                            int rows, int start, int n, double gamma) {
    for (int row = 0; row < rows; ++row) {
        double* current = matrix[row];
        double dot = 0.0;
        for (int i = start; i < n; ++i) {
            dot += current[i] * vector[i];
        }
        dot *= gamma;
        for (int i = start; i < n; ++i) {
            current[i] -= dot * vector[i];
        }
    }
}
