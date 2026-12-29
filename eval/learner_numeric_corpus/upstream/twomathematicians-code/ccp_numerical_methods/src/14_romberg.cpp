/**
 * 14_romberg.cpp — Romberg Integration
 *
 * Applies Richardson extrapolation to the trapezoidal rule, producing
 * increasingly accurate estimates.  The tableau is:
 *
 *   R(0,0) = Trapezoidal with 1 panel
 *   R(i,0) = Trapezoidal with 2^i panels
 *   R(i,j) = R(i,j-1) + [R(i,j-1) - R(i-1,j-1)] / (4^j - 1)
 *
 * Build:     g++ -std=c++17 -Iinclude src/14_romberg.cpp -o 14_romberg
 * Run:       ./14_romberg
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = sin(x), ∫_0^π sin(x) dx = 2
    return std::sin(x);
}

int main() {
    nm::print_header("Romberg Integration — Richardson Extrapolation");

    double a       = nm::prompt_double("Enter lower limit (a): ");
    double b       = nm::prompt_double("Enter upper limit (b): ");
    int max_iter   = nm::prompt_int("Enter maximum Romberg iterations (typically 5-10): ");
    double tol     = nm::prompt_double("Enter tolerance: ");

    // R table: R[i][j], i = row (panels = 2^i), j = column (extrapolation order)
    std::vector<std::vector<double>> R(max_iter, std::vector<double>(max_iter, 0.0));

    // R(0,0): trapezoidal with 1 panel
    R[0][0] = (b - a) / 2.0 * (f(a) + f(b));

    std::cout << "\nRomberg Extrapolation Table:\n\n";

    for (int i = 1; i < max_iter; ++i) {
        int n = 1 << i;  // 2^i panels
        double h = (b - a) / n;

        // Composite trapezoidal with 2^i panels
        double sum = 0.0;
        for (int k = 1; k <= n - 1; k += 2) {  // only new odd points
            sum += f(a + k * h);
        }
        R[i][0] = R[i - 1][0] / 2.0 + h * sum;

        // Richardson extrapolation
        for (int j = 1; j <= i; ++j) {
            double factor = std::pow(4.0, j);
            R[i][j] = R[i][j - 1] + (R[i][j - 1] - R[i - 1][j - 1]) / (factor - 1.0);
        }

        // Print row
        std::cout << "n=" << std::setw(6) << n;
        for (int j = 0; j <= i; ++j) {
            std::cout << "  " << std::fixed << std::setprecision(10) << std::setw(16) << R[i][j];
        }
        std::cout << "\n";

        // Check convergence
        if (i > 0 && std::fabs(R[i][i] - R[i - 1][i - 1]) < tol) {
            std::cout << "\nConverged at iteration " << i << ".\n";
            break;
        }
    }

    // Best estimate is R[max_iter-1][max_iter-1]
    int best_i = max_iter - 1;
    std::cout << "\nBest estimate (R[" << best_i << "][" << best_i << "]) = "
              << std::setprecision(10) << R[best_i][best_i] << "\n";

    return 0;
}
