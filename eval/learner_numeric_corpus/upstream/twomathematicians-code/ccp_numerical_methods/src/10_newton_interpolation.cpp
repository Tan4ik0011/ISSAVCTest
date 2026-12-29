/**
 * 10_newton_interpolation.cpp — Newton's Divided Difference Interpolation
 *
 * Constructs the interpolating polynomial using divided differences,
 * which allows incremental addition of new data points without recomputing
 * everything from scratch.
 *
 * P(x) = f[x0] + f[x0,x1](x-x0) + f[x0,x1,x2](x-x0)(x-x1) + ...
 *
 * Build:     g++ -std=c++17 -Iinclude src/10_newton_interpolation.cpp -o 10_newton_interpolation
 * Run:       ./10_newton_interpolation
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <iomanip>

int main() {
    nm::print_header("Newton's Divided Difference Interpolation");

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

    // ── Build divided-difference table ──
    std::vector<std::vector<double>> dd(n, std::vector<double>(n, 0.0));
    for (int i = 0; i < n; ++i) dd[i][0] = Y[i];

    for (int j = 1; j < n; ++j) {
        for (int i = 0; i < n - j; ++i) {
            dd[i][j] = (dd[i + 1][j - 1] - dd[i][j - 1]) / (X[i + j] - X[i]);
        }
    }

    // Display the table
    std::cout << "\nDivided Difference Table:\n";
    for (int i = 0; i < n; ++i) {
        for (int j = 0; j < n - i; ++j) {
            std::cout << std::fixed << std::setw(14) << std::setprecision(6) << dd[i][j];
        }
        std::cout << "\n";
    }

    // ── Evaluate Newton polynomial ──
    double result = dd[0][0];
    double product = 1.0;

    std::cout << "\nPolynomial terms:\n";
    std::cout << "  " << std::setprecision(8) << dd[0][0];

    for (int j = 1; j < n; ++j) {
        product *= (xval - X[j - 1]);
        result += dd[0][j] * product;

        std::cout << " + (" << dd[0][j] << ")";
        for (int k = 0; k < j; ++k)
            std::cout << " * (x - " << X[k] << ")";
    }
    std::cout << "\n";

    nm::print_separator();
    std::cout << "P(" << xval << ") = " << std::setprecision(10) << result << "\n";

    return 0;
}
