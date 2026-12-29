#pragma once
#include "NumLA/core/matrix.hpp"

// Returns det(E), which is either +1.0 or -1.0, in O(n^3) or O(n^2) depending on sparsity
template <std::size_t N>
double compute_elimination_matrix_det(NumLA::Matrix<double, N, N> E) {
    int swap_count = 0;
    const double EPS = 1e-9;

    for (int col = 0; col < N; ++col) {
        // Find pivot row with the largest absolute value in current column
        int max_row = col;
        double max_val = std::abs(E(col, col));
        for (int row = col + 1; row < N; ++row) {
            double val = std::abs(E(row, col));
            if (val > max_val) {
                max_val = val;
                max_row = row;
            }
        }

        // Check for singularity
        if (max_val < EPS) {
            return 0.0;
        }

        // If a row exchange is needed, update the swap counter
        if (max_row != col) {
            std::swap(E(col, col), E(max_row, col));
            swap_count++;
        }

        // Eliminate entries below the pivot
        for (int row = col + 1; row < N; ++row) {
            if (std::abs(E(row, col)) > EPS) {
                double factor = E(row, col) / E(col, col);
                for (int j = col; j < N; ++j) {
                    E(row, j) -= factor * E(col, j);
                }
            }
        }
    }

    // Multiply the diagonals: for an elimination matrix, 
    // prod(diag) * (-1)^swap_count resolves cleanly to +1 or -1
    double diag_prod = 1.0;
    for (int i = 0; i < N; ++i) {
        diag_prod *= E(i, i);
    }

    double det = (swap_count % 2 == 1 ? -1.0 : 1.0) * diag_prod;
    return (det > 0.0) ? 1.0 : -1.0;
}