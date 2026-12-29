/**
 * 05_gauss_elimination.cpp — Gaussian Elimination with Partial Pivoting
 *
 * Solves Ax = b by transforming the augmented matrix [A|b] into upper
 * triangular form via row operations, then back-substituting.
 *
 * Time complexity: O(n^3)
 *
 * Build:     g++ -std=c++17 -Iinclude src/05_gauss_elimination.cpp -o 05_gauss_elimination
 * Run:       ./05_gauss_elimination
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

int main() {
    nm::print_header("Gaussian Elimination — Linear System Solver");

    int n = nm::prompt_int("Enter the number of equations (n): ");

    std::vector<std::vector<double>> A(n, std::vector<double>(n + 1));

    std::cout << "\nEnter the augmented matrix [A|b] row by row:\n";
    for (int i = 0; i < n; ++i) {
        for (int j = 0; j <= n; ++j) {
            std::cout << "  A[" << i << "][" << j << "]: ";
            std::cin >> A[i][j];
        }
    }

    // ── Forward elimination with partial pivoting ──
    for (int col = 0; col < n; ++col) {
        // Find pivot
        int pivot = col;
        for (int row = col + 1; row < n; ++row) {
            if (std::fabs(A[row][col]) > std::fabs(A[pivot][col]))
                pivot = row;
        }

        if (std::fabs(A[pivot][col]) < 1e-12) {
            std::cerr << "Error: Matrix is singular or nearly singular.\n";
            return 1;
        }

        // Swap rows
        if (pivot != col) {
            std::swap(A[col], A[pivot]);
        }

        // Eliminate below
        for (int row = col + 1; row < n; ++row) {
            double factor = A[row][col] / A[col][col];
            for (int j = col; j <= n; ++j) {
                A[row][j] -= factor * A[col][j];
            }
        }
    }

    // ── Back substitution ──
    std::vector<double> x(n);
    for (int i = n - 1; i >= 0; --i) {
        x[i] = A[i][n];
        for (int j = i + 1; j < n; ++j) {
            x[i] -= A[i][j] * x[j];
        }
        x[i] /= A[i][i];
    }

    // ── Display solution ──
    std::cout << "\nSolution vector:\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  x[" << i << "] = " << std::fixed
                  << std::setprecision(8) << x[i] << "\n";
    }

    // Verification
    std::cout << "\nVerification (Ax):\n";
    // We'd need the original A — for simplicity we skip full verification here
    std::cout << "  (Compare against original b vector to verify.)\n";

    return 0;
}
