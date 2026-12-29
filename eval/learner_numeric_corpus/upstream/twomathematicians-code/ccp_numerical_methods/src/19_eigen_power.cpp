/**
 * 19_eigen_power.cpp — Power Method for Dominant Eigenvalue
 *
 * Iteratively applies A*v and normalizes to converge to the eigenvector
 * corresponding to the eigenvalue of largest magnitude.
 *
 * v_{k+1} = A * v_k / ||A * v_k||
 * λ       ≈ v_k^T * A * v_k / v_k^T * v_k   (Rayleigh quotient)
 *
 * Build:     g++ -std=c++17 -Iinclude src/19_eigen_power.cpp -o 19_eigen_power
 * Run:       ./19_eigen_power
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

int main() {
    nm::print_header("Power Method — Dominant Eigenvalue");

    int n = nm::prompt_int("Enter matrix dimension (n): ");

    std::vector<std::vector<double>> A(n, std::vector<double>(n));
    std::cout << "\nEnter matrix A row by row:\n";
    for (int i = 0; i < n; ++i)
        for (int j = 0; j < n; ++j) {
            std::cout << "  A[" << i << "][" << j << "]: ";
            std::cin >> A[i][j];
        }

    double tol   = nm::prompt_double("Enter tolerance: ");
    int max_iter = nm::prompt_int("Enter maximum iterations: ");

    // Initial eigenvector guess (all 1s)
    std::vector<double> v(n, 1.0);
    double norm = nm::vec_norm(v);
    for (auto& x : v) x /= norm;

    std::cout << "\n" << std::string(72, '-') << "\n";
    std::cout << std::setw(8) << "Iter"
              << std::setw(16) << "Eigenvalue (λ)"
              << std::setw(16) << "Δλ" << "  Eigenvector\n";
    std::cout << std::string(72, '-') << "\n";

    double lambda_old = 0.0;
    for (int iter = 0; iter < max_iter; ++iter) {
        // Multiply: w = A * v
        std::vector<double> w = nm::mat_vec_mul(A, v);

        // Rayleigh quotient: λ = v^T * w / v^T * v
        double vtv = 0.0, vtw = 0.0;
        for (int i = 0; i < n; ++i) {
            vtv += v[i] * v[i];
            vtw += v[i] * w[i];
        }
        double lambda = vtw / vtv;

        // Normalize w
        double wnorm = nm::vec_norm(w);
        for (auto& x : w) x /= wnorm;

        double delta = std::fabs(lambda - lambda_old);

        std::cout << std::setw(8) << iter + 1
                  << std::setw(16) << std::fixed << std::setprecision(10) << lambda
                  << std::setw(16) << std::scientific << std::setprecision(4) << delta << "  [";
        for (int i = 0; i < n; ++i) {
            std::cout << std::fixed << std::setprecision(6) << w[i];
            if (i < n - 1) std::cout << ", ";
        }
        std::cout << "]\n";

        if (delta < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << iter + 1 << " iterations.\n";
            std::cout << "Dominant eigenvalue λ = " << std::setprecision(10) << lambda << "\n";
            std::cout << "Corresponding eigenvector:\n  ";
            for (int i = 0; i < n; ++i)
                std::cout << w[i] << (i < n - 1 ? ", " : "");
            std::cout << "\n";
            return 0;
        }

        v = w;
        lambda_old = lambda;
    }

    std::cout << "\nMethod did not converge within " << max_iter << " iterations.\n";
    return 0;
}
