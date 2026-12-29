// Manual research adapter; see corpus labels.json for original, constraints and omitted work.
void eigen_right_double(double* matrix, const double* vector, int count, int pitch, int first, int end, double coefficient) {
    for (int row = 0; row < count; ++row) {
        double* data = matrix + row * pitch;
        double sum = 0.0;
        for (int j = first; j < end; ++j) { sum = sum + vector[j] * data[j]; }
        sum = coefficient * sum;
        for (int j = first; j < end; ++j) { data[j] = data[j] - vector[j] * sum; }
    }
}
