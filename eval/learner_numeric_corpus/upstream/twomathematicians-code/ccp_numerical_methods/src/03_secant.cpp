/**
 * 03_secant.cpp — Secant Method for Root Finding
 *
 * A derivative-free variant of Newton-Raphson that approximates f'(x) using
 * a finite difference between two previous iterates.
 *
 * Formula:  x_{n+1} = x_n - f(x_n) * (x_n - x_{n-1}) / (f(x_n) - f(x_{n-1}))
 *
 * Build:     g++ -std=c++17 -Iinclude src/03_secant.cpp -o 03_secant
 * Run:       ./03_secant
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = x^3 - x - 2
    return x * x * x - x - 2.0;
}

int main() {
    nm::print_header("Secant Method — Root Finding");

    double x0   = nm::prompt_double("Enter first initial guess (x0): ");
    double x1   = nm::prompt_double("Enter second initial guess (x1): ");
    double tol   = nm::prompt_double("Enter tolerance: ");
    int max_iter = nm::prompt_int("Enter maximum iterations: ");

    std::cout << "\n" << std::string(72, '-') << "\n";
    std::cout << std::setw(8)  << "Iter"
              << std::setw(16) << "x_{n-1}"
              << std::setw(16) << "x_n"
              << std::setw(16) << "x_{n+1}"
              << std::setw(16) << "f(x_{n+1})" << "\n";
    std::cout << std::string(72, '-') << "\n";

    double prev = x0;
    double curr = x1;

    for (int i = 0; i < max_iter; ++i) {
        double f_prev = f(prev);
        double f_curr = f(curr);
        double denom  = f_curr - f_prev;

        if (std::fabs(denom) < 1e-14) {
            std::cerr << "\nDenominator is zero — method cannot continue.\n";
            return 1;
        }

        double x_new = curr - f_curr * (curr - prev) / denom;

        std::cout << std::setw(8)  << i + 1
                  << std::setw(16) << std::fixed << std::setprecision(8) << prev
                  << std::setw(16) << curr
                  << std::setw(16) << x_new
                  << std::setw(16) << f(x_new) << "\n";

        if (std::fabs(x_new - curr) < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << i + 1 << " iterations.\n";
            std::cout << "Root ≈ " << std::setprecision(10) << x_new << "\n";
            std::cout << "f(root) = " << f(x_new) << "\n";
            return 0;
        }

        prev = curr;
        curr = x_new;
    }

    std::cout << "\nMethod did not converge within " << max_iter << " iterations.\n";
    return 0;
}
