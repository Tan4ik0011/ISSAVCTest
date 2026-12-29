/**
 * 09_lagrange_interpolation.cpp — Lagrange Polynomial Interpolation
 *
 * Given (n+1) data points, constructs the unique degree-n polynomial that
 * passes through all points using Lagrange basis polynomials:
 *
 * P(x) = Σ_{i=0}^{n} y_i * L_i(x),  where L_i(x) = Π_{j≠i} (x - x_j) / (x_i - x_j)
 *
 * Build:     g++ -std=c++17 -Iinclude src/09_lagrange_interpolation.cpp -o 09_lagrange_interpolation
 * Run:       ./09_lagrange_interpolation
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <iomanip>

int main() {
    nm::print_header("Lagrange Polynomial Interpolation");

    int n = nm::prompt_int("Enter number of data points: ");

    std::vector<double> X(n), Y(n);
    std::cout << "\nEnter data points (x, y):\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  Point " << i << " — x: ";
        std::cin >> X[i];
        std::cout << "            y: ";
        std::cin >> Y[i];
    }

    double xval = nm::prompt_double("\nEnter value to interpolate at (x): ");

    // ── Compute Lagrange interpolation ──
    double result = 0.0;

    std::cout << "\nLagrange basis values at x = " << xval << ":\n";
    for (int i = 0; i < n; ++i) {
        double Li = 1.0;
        for (int j = 0; j < n; ++j) {
            if (j != i) {
                Li *= (xval - X[j]) / (X[i] - X[j]);
            }
        }
        double term = Li * Y[i];
        result += term;

        std::cout << "  L" << i << "(" << xval << ") = " << std::fixed
                  << std::setprecision(8) << Li
                  << "  → term = " << term << "\n";
    }

    nm::print_separator();
    std::cout << "P(" << xval << ") = " << std::setprecision(10) << result << "\n";

    return 0;
}
