/**
 * 15_forward_difference.cpp — Forward Finite Difference Approximation
 *
 * Approximates derivatives using finite differences with forward, backward,
 * and central schemes.  Displays convergence as step size h decreases.
 *
 * Forward:  f'(x) ≈ [f(x+h) - f(x)] / h            O(h)
 * Central:  f'(x) ≈ [f(x+h) - f(x-h)] / (2h)      O(h^2)
 *
 * Build:     g++ -std=c++17 -Iinclude src/15_forward_difference.cpp -o 15_forward_difference
 * Run:       ./15_forward_difference
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = x^2 * sin(x)
    return x * x * std::sin(x);
}

double f_exact(double x) {
    // Exact derivative: f'(x) = 2x*sin(x) + x^2*cos(x)
    return 2.0 * x * std::sin(x) + x * x * std::cos(x);
}

double f2_exact(double x) {
    // Exact second derivative: f''(x) = 2*sin(x) + 4x*cos(x) - x^2*sin(x)
    return 2.0 * std::sin(x) + 4.0 * x * std::cos(x) - x * x * std::sin(x);
}

int main() {
    nm::print_header("Finite Difference Methods — Numerical Differentiation");

    double x    = nm::prompt_double("Enter point of evaluation (x): ");
    int n_steps = nm::prompt_int("Enter number of step-size refinements: ");

    std::cout << "\nExact f'(" << x << ")   = " << std::setprecision(10) << f_exact(x) << "\n";
    std::cout << "Exact f''(" << x << ")  = " << f2_exact(x) << "\n\n";

    std::cout << std::string(100, '-') << "\n";
    std::cout << std::setw(6)  << "Step"
              << std::setw(14) << "h"
              << std::setw(18) << "Forward f'"
              << std::setw(18) << "Error_fwd"
              << std::setw(18) << "Central f'"
              << std::setw(18) << "Error_ctr"
              << std::setw(18) << "Central f''"
              << std::setw(18) << "Error_2nd" << "\n";
    std::cout << std::string(100, '-') << "\n";

    double h = 1.0;
    for (int i = 0; i < n_steps; ++i) {
        double h_abs = h;

        // First derivative — forward difference
        double fwd = (f(x + h) - f(x)) / h;
        double err_fwd = std::fabs(fwd - f_exact(x));

        // First derivative — central difference
        double ctr = (f(x + h) - f(x - h)) / (2.0 * h);
        double err_ctr = std::fabs(ctr - f_exact(x));

        // Second derivative — central difference
        double f2nd = (f(x + h) - 2.0 * f(x) + f(x - h)) / (h * h);
        double err_2nd = std::fabs(f2nd - f2_exact(x));

        std::cout << std::setw(6)  << i
                  << std::setw(14) << std::scientific << std::setprecision(2) << h_abs
                  << std::setw(18) << std::fixed << std::setprecision(10) << fwd
                  << std::setw(18) << std::scientific << std::setprecision(4) << err_fwd
                  << std::setw(18) << std::fixed << std::setprecision(10) << ctr
                  << std::setw(18) << std::scientific << std::setprecision(4) << err_ctr
                  << std::setw(18) << std::fixed << std::setprecision(10) << f2nd
                  << std::setw(18) << std::scientific << std::setprecision(4) << err_2nd << "\n";

        h /= 10.0;  // reduce step size by factor of 10
    }

    std::cout << std::string(100, '-') << "\n";
    return 0;
}
