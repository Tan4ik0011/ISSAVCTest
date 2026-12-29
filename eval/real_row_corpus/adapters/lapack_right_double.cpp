// Manual research adapter; see corpus labels.json for original, constraints and omitted work.
void lapack_right_double(double* c, const double* v, int rows, int lda, int start, int n, double tau) {
    for (int r = 0; r < rows; ++r) {
        double work = 0.0;
        for (int j = start; j < n; ++j) { work += c[r * lda + j] * v[j]; }
        work *= tau;
        for (int j = start; j < n; ++j) { c[r * lda + j] -= work * v[j]; }
    }
}
