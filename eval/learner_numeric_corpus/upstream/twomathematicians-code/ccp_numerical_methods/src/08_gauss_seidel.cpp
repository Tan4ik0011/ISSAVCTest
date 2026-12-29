/**
 * 08_gauss_seidel.cpp — Gauss-Seidel Iterative Method for Linear Systems
 *
 * Similar to Jacobi, but uses the latest updated values immediately (in-place),
 * which typically leads to faster convergence.
 *
 * x_i^{(k+1)} = (1 / a_{ii}) * (b_i - Σ_{j<i} a_{ij} * x_j^{(k+1)} - Σ_{j>i} a_{ij} * x_j^{(k)})
 *
 * Build:     g++ -std=c++17 -Iinclude src/08_gauss_seidel.cpp -o 08_gauss_seidel
 * Run:       ./08_gauss_seidel
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

int main() {
    nm::print_header("Gauss-Seidel Iterative Method — Linear System Solver");

    int n = nm::prompt_int("Enter the matrix dimension (n): ");

    std::vector<std::vector<double>> A(n, std::vector<double>(n));
    std::vector<double> b(n);
    std::vector<double> x(n, 0.0);  // initial guess = 0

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

    double tol   = nm::prompt_double("Enter tolerance: ");
    int max_iter = nm::prompt_int("Enter maximum iterations: ");

    std::cout << "\n" << std::string(72, '-') << "\n";
    std::cout << std::setw(8) << "Iter" << std::setw(14) << "Error" << "  x vector\n";
    std::cout << std::string(72, '-') << "\n";

    for (int iter = 0; iter < max_iter; ++iter) {
        std::vector<double> x_old = x;

        for (int i = 0; i < n; ++i) {
            double sum = 0.0;
            for (int j = 0; j < n; ++j) {
                if (j != i) sum += A[i][j] * x[j];
            }
            x[i] = (b[i] - sum) / A[i][i];
        }

        double err = nm::vec_max_diff(x, x_old);

        std::cout << std::setw(8) << iter + 1
                  << std::setw(14) << std::scientific << std::setprecision(4) << err << "  [";
        for (int i = 0; i < n; ++i) {
            std::cout << std::fixed << std::setprecision(6) << x[i];
            if (i < n - 1) std::cout << ", ";
        }
        std::cout << "]\n";

        if (err < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << iter + 1 << " iterations.\n";
            break;
        }
    }

    std::cout << "\nFinal solution:\n";
    for (int i = 0; i < n; ++i)
        std::cout << "  x[" << i << "] = " << std::fixed
                  << std::setprecision(10) << x[i] << "\n";

    return 0;
}
