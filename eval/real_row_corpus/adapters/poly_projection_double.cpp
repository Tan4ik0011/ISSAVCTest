// Manual research adapter; see corpus labels.json for original, constraints and omitted work.
void poly_projection_double(double* transposed, const double* q_column, int columns, int ld, int begin, int end, double coefficient) {
    for (int col = 0; col < columns; ++col) {
        double sum = 0.0;
        for (int i = begin; i < end; ++i) { sum += q_column[i] * transposed[col * ld + i]; }
        sum *= coefficient;
        for (int i = begin; i < end; ++i) { transposed[col * ld + i] -= q_column[i] * sum; }
    }
}
