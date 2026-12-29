// Manual research adapter; see corpus labels.json for original, constraints and omitted work.
void lapack_right_float(float* c, const float* v, int rows, int lda, int start, int n, float tau) {
    for (int r = 0; r < rows; ++r) {
        float work = 0.0f;
        for (int j = start; j < n; ++j) { work += c[r * lda + j] * v[j]; }
        work *= tau;
        for (int j = start; j < n; ++j) { c[r * lda + j] -= work * v[j]; }
    }
}
