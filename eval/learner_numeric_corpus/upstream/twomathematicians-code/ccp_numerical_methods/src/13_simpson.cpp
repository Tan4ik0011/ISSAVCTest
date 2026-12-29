/**
 * 13_simpson.cpp — Composite Simpson's 1/3 Rule for Numerical Integration
 *
 * Uses quadratic polynomial approximations over pairs of subintervals.
 * Requires an even number of subintervals.
 *
 * ∫ f(x) dx ≈ (h/3) * [f(x0) + 4Σf(x_odd) + 2Σf(x_even, excl endpoints) + f(x_n)]
 *
 * Build:     g++ -std=c++17 -Iinclude src/13_simpson.cpp -o 13_simpson
 * Run:       ./13_simpson
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = sin(x), ∫_0^π sin(x) dx = 2
    return std::sin(x);
}

int main() {
    nm::print_header("Composite Simpson's 1/3 Rule — Numerical Integration");

    double a    = nm::prompt_double("Enter lower limit (a): ");
    double b    = nm::prompt_double("Enter upper limit (b): ");
    int n       = nm::prompt_int("Enter number of subintervals (n, must be even): ");

    if (n <= 0 || n % 2 != 0) {
        std::cerr << "Error: n must be a positive even number.\n";
        return 1;
    }

    double h = (b - a) / n;

    double sum = f(a) + f(b);  // endpoints weight = 1

    std::cout << "\n" << std::string(56, '-') << "\n";
    std::cout << std::setw(8)  << "i"
              << std::setw(16) << "x_i"
              << std::setw(16) << "f(x_i)"
              << std::setw(8)  << "weight" << "\n";
    std::cout << std::string(56, '-') << "\n";

    std::cout << std::setw(8)  << 0
              << std::setw(16) << std::fixed << std::setprecision(8) << a
              << std::setw(16) << f(a)
              << std::setw(8)  << 1 << "\n";

    for (int i = 1; i < n; ++i) {
        double xi = a + i * h;
        double fi = f(xi);
        double weight = (i % 2 == 0) ? 2.0 : 4.0;
        sum += weight * fi;

        std::cout << std::setw(8)  << i
                  << std::setw(16) << xi
                  << std::setw(16) << fi
                  << std::setw(8)  << weight << "\n";
    }

    std::cout << std::setw(8)  << n
              << std::setw(16) << b
              << std::setw(16) << f(b)
              << std::setw(8)  << 1 << "\n";

    double result = h * sum / 3.0;

    std::cout << std::string(56, '-') << "\n";
    std::cout << "h = " << h << "\n\n";
    std::cout << "Approximate integral ≈ " << std::setprecision(10) << result << "\n";
    std::cout << "(Error estimate ≈ " << std::scientific
              << -(b - a) * std::pow(h, 4) / 180.0
              << " — bound on truncation error)\n";

    return 0;
}
