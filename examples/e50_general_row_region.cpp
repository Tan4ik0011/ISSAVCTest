// Own integration control: a full file with helpers, namespace and return.
// It is not an external corpus example.
static double prepare_coefficient(double value) { return value * 0.5; }

namespace numerical {
double apply_rows(double* matrix, const double* vector,
                  int rows, int lda, int start, int n, double gamma) {
    const double status = prepare_coefficient(gamma);
    if (gamma == 0.0) return status;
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
    return status + (n > 0 ? matrix[n - 1] : 0.0);
}
}
