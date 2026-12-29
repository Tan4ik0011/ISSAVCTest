void householder_phase(double* matrix, const double* vector,
                       int rows, int pitch, int begin, int end, double gamma,
                       int pitch_extra, int origin_shift, int end_trim, double damping) {
    const int lda = pitch + pitch_extra;
    const int first = begin + origin_shift;
    const int last = end - end_trim;
    const double gain = damping * 0.5;
    for (int row = 0; row < rows; ++row) {
        for (int i = first; i < last; ++i) {
            matrix[row * lda + i] *= gain;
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
            matrix[row * lda + i] += gain * vector[i];
        }
    }
}
