/**
 * 16_central_difference.cpp — Higher-Order Finite Difference Approximations
 *
 * Implements 5-point stencil formulas for first and second derivatives,
 * providing O(h^4) accuracy:
 *
 * f'(x)  ≈ [-f(x+2h) + 8f(x+h) - 8f(x-h) + f(x-2h)] / (12h)   O(h^4)
 * f''(x) ≈ [-f(x+2h) + 16f(x+h) - 30f(x) + 16f(x-h) - f(x-2h)] / (12h^2)  O(h^4)
 *
 * Build:     g++ -std=c++17 -Iinclude src/16_central_difference.cpp -o 16_central_difference
 * Run:       ./16_central_difference
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = e^x * cos(x)
    return std::exp(x) * std::cos(x);
}

double f_prime_exact(double x) {
    return std::exp(x) * (std::cos(x) - std::sin(x));
}

double f_double_prime_exact(double x) {
    return -2.0 * std::exp(x) * std::sin(x);
}

int main() {
    nm::print_header("Higher-Order Central Difference — 5-Point Stencil");

    double x    = nm::prompt_double("Enter point of evaluation (x): ");
    int n_steps = nm::prompt_int("Enter number of step-size refinements: ");

    std::cout << "\nExact f'(" << x << ")   = " << std::setprecision(10) << f_prime_exact(x) << "\n";
    std::cout << "Exact f''(" << x << ")  = " << f_double_prime_exact(x) << "\n\n";

    std::cout << std::string(90, '-') << "\n";
    std::cout << std::setw(6)  << "Step"
              << std::setw(14) << "h"
              << std::setw(18) << "5pt f'"
              << std::setw(14) << "Error"
              << std::setw(18) << "5pt f''"
              << std::setw(14) << "Error" << "\n";
    std::cout << std::string(90, '-') << "\n";

    double h = 0.5;
    for (int i = 0; i < n_steps; ++i) {
        // 5-point first derivative
        double fp = (-f(x + 2*h) + 8.0*f(x + h) - 8.0*f(x - h) + f(x - 2*h)) / (12.0 * h);
        double err_fp = std::fabs(fp - f_prime_exact(x));

        // 5-point second derivative
        double fpp = (-f(x + 2*h) + 16.0*f(x + h) - 30.0*f(x) + 16.0*f(x - h) - f(x - 2*h))
                     / (12.0 * h * h);
        double err_fpp = std::fabs(fpp - f_double_prime_exact(x));

        std::cout << std::setw(6)  << i
                  << std::setw(14) << std::scientific << std::setprecision(2) << h
                  << std::setw(18) << std::fixed << std::setprecision(10) << fp
                  << std::setw(14) << std::scientific << std::setprecision(4) << err_fp
                  << std::setw(18) << std::fixed << std::setprecision(10) << fpp
                  << std::setw(14) << std::scientific << std::setprecision(4) << err_fpp << "\n";

        h /= 2.0;
    }

    std::cout << std::string(90, '-') << "\n";
    return 0;
}
