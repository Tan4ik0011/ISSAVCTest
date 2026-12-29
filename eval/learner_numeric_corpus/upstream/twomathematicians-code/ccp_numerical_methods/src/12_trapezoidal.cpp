/**
 * 12_trapezoidal.cpp — Composite Trapezoidal Rule for Numerical Integration
 *
 * Approximates ∫_{a}^{b} f(x) dx using the trapezoidal rule with n subintervals.
 *
 * ∫ f(x) dx ≈ (h/2) * [f(x0) + 2Σf(x_i) + f(x_n)]
 * where h = (b - a) / n
 *
 * Build:     g++ -std=c++17 -Iinclude src/12_trapezoidal.cpp -o 12_trapezoidal
 * Run:       ./12_trapezoidal
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>
#include <functional>

double f(double x) {
    // Example: f(x) = sin(x), ∫_0^π sin(x) dx = 2
    return std::sin(x);
}

int main() {
    nm::print_header("Composite Trapezoidal Rule — Numerical Integration");

    double a    = nm::prompt_double("Enter lower limit (a): ");
    double b    = nm::prompt_double("Enter upper limit (b): ");
    int n       = nm::prompt_int("Enter number of subintervals (n): ");

    if (n <= 0) {
        std::cerr << "Error: n must be positive.\n";
        return 1;
    }

    double h = (b - a) / n;

    // Display evaluation points
    std::cout << "\n" << std::string(56, '-') << "\n";
    std::cout << std::setw(8)  << "i"
              << std::setw(16) << "x_i"
              << std::setw(16) << "f(x_i)"
              << std::setw(8)  << "weight" << "\n";
    std::cout << std::string(56, '-') << "\n";

    double sum = 0.0;
    for (int i = 0; i <= n; ++i) {
        double xi = a + i * h;
        double fi = f(xi);
        double weight = (i == 0 || i == n) ? 1.0 : 2.0;
        sum += weight * fi;

        std::cout << std::setw(8)  << i
                  << std::setw(16) << std::fixed << std::setprecision(8) << xi
                  << std::setw(16) << fi
                  << std::setw(8)  << weight << "\n";
    }

    double result = h * sum / 2.0;

    std::cout << std::string(56, '-') << "\n";
    std::cout << "h = " << h << "\n\n";
    std::cout << "Approximate integral ≈ " << std::setprecision(10) << result << "\n";
    std::cout << "(Error estimate ≈ " << std::scientific
              << -(b - a) * h * h / 12.0 << " — bound on truncation error)\n";

    return 0;
}
