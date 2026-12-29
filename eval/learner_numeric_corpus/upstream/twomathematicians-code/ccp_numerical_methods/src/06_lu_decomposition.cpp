/**
 * 06_lu_decomposition.cpp — LU Decomposition (Doolittle's Method)
 *
 * Factors A = L * U, where L is lower-triangular with unit diagonal and U is
 * upper-triangular.  Then solves Ax = b as:
 *   1) Forward substitution:  Ly = b
 *   2) Back substitution:      Ux = y
 *
 * Build:     g++ -std=c++17 -Iinclude src/06_lu_decomposition.cpp -o 06_lu_decomposition
 * Run:       ./06_lu_decomposition
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

int main() {
    nm::print_header("LU Decomposition (Doolittle) — Linear System Solver");

    int n = nm::prompt_int("Enter the matrix dimension (n): ");

    std::vector<std::vector<double>> A(n, std::vector<double>(n));
    std::vector<double> b(n);

    std::cout << "\nEnter matrix A row by row:\n";
    for (int i = 0; i < n; ++i)
        for (int j = 0; j < n; ++j) {
            std::cout << "  A[" << i << "][" << j << "]: ";
            std::cin >> A[i][j];
        }

    std::cout << "\nEnter vector b:\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  b[" << i << "]: ";
        std::cin >> b[i];
    }

    // ── LU factorisation (Doolittle) ──
    std::vector<std::vector<double>> L(n, std::vector<double>(n, 0.0));
    std::vector<std::vector<double>> U(n, std::vector<double>(n, 0.0));

    for (int i = 0; i < n; ++i) {
        // Upper triangular
        for (int j = i; j < n; ++j) {
            double sum = 0.0;
            for (int k = 0; k < i; ++k)
                sum += L[i][k] * U[k][j];
            U[i][j] = A[i][j] - sum;
        }
        // Lower triangular
        for (int j = i; j < n; ++j) {
            if (i == j) {
                L[i][i] = 1.0;
            } else {
                double sum = 0.0;
                for (int k = 0; k < i; ++k)
                    sum += L[j][k] * U[k][i];
                L[j][i] = (A[j][i] - sum) / U[i][i];
            }
        }
    }

    nm::print_matrix("\nL matrix", L);
    nm::print_matrix("\nU matrix", U);

    // ── Forward substitution: Ly = b ──
    std::vector<double> y(n);
    for (int i = 0; i < n; ++i) {
        double sum = 0.0;
        for (int j = 0; j < i; ++j)
            sum += L[i][j] * y[j];
        y[i] = b[i] - sum;
    }

    // ── Back substitution: Ux = y ──
    std::vector<double> x(n);
    for (int i = n - 1; i >= 0; --i) {
        double sum = 0.0;
        for (int j = i + 1; j < n; ++j)
            sum += U[i][j] * x[j];
        x[i] = (y[i] - sum) / U[i][i];
    }

    // ── Display solution ──
    std::cout << "\nSolution vector:\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  x[" << i << "] = " << std::fixed
                  << std::setprecision(8) << x[i] << "\n";
    }

    // Verification: compute Ax and compare to b
    std::vector<double> Ax = nm::mat_vec_mul(A, x);
    std::cout << "\nVerification (Ax vs b):\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  Ax[" << i << "] = " << std::setprecision(8) << Ax[i]
                  << "  |  b[" << i << "] = " << b[i]
                  << "  |  error = " << std::fabs(Ax[i] - b[i]) << "\n";
    }

    return 0;
}
