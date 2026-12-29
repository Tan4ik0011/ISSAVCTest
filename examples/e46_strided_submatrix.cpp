// An offset submatrix and a strided shared vector; views are proved by AST.
void strided_projection(double* matrix, const double* vector,
                        int rows, int lda, int start, int n, double gamma,
                        int matrix_offset, int vector_offset, int vector_step) {
    double* block = matrix + matrix_offset;
    const double* direction = vector + vector_offset;
    if (gamma == 0.0) return;
    for (int row = 0; row < rows; ++row) {
        double* current = block + row * lda;
        double dot = 0.0;
        for (int i = start; i < n; ++i) {
            dot += current[i] * direction[i * vector_step];
        }
        dot *= gamma;
        for (int i = start; i < n; ++i) {
            current[i] -= dot * direction[i * vector_step];
        }
    }
}
