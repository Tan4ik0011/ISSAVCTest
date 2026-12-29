/**
 * 01_bisection.cpp — Bisection Method for Root Finding
 *
 * Finds a root of f(x) = 0 on interval [a, b] where f(a) and f(b) have
 * opposite signs. The method repeatedly halves the interval and selects the
 * subinterval containing the sign change.
 *
 * Formula:  x_mid = (a + b) / 2
 * Update:   f(a) * f(x_mid) < 0 → b = x_mid
 *           else                  → a = x_mid
 *
 * Build:     g++ -std=c++17 -Iinclude src/01_bisection.cpp -o 01_bisection
 * Run:       ./01_bisection
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = x^3 - x - 2  (root near 1.5214)
    return x * x * x - x - 2.0;
}

int main() {
    nm::print_header("Bisection Method — Root Finding");

    double a = nm::prompt_double("Enter lower bound (a): ");
    double b = nm::prompt_double("Enter upper bound (b): ");
    double tol = nm::prompt_double("Enter tolerance: ");
    int max_iter = nm::prompt_int("Enter maximum iterations: ");

    if (f(a) * f(b) > 0) {
        std::cerr << "Error: f(a) and f(b) must have opposite signs.\n";
        return 1;
    }

    std::cout << "\n" << std::string(72, '-') << "\n";
    std::cout << std::setw(8)  << "Iter"
              << std::setw(16) << "a"
              << std::setw(16) << "b"
              << std::setw(16) << "x_mid"
              << std::setw(16) << "f(x_mid)" << "\n";
    std::cout << std::string(72, '-') << "\n";

    double x_mid = (a + b) / 2.0;
    for (int i = 0; i < max_iter; ++i) {
        x_mid = (a + b) / 2.0;
        double fx = f(x_mid);

        std::cout << std::setw(8)  << i + 1
                  << std::setw(16) << std::fixed << std::setprecision(8) << a
                  << std::setw(16) << b
                  << std::setw(16) << x_mid
                  << std::setw(16) << fx << "\n";

        if (std::fabs(fx) < tol || (b - a) / 2.0 < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << i + 1 << " iterations.\n";
            std::cout << "Root ≈ " << std::setprecision(10) << x_mid << "\n";
            std::cout << "f(root) = " << f(x_mid) << "\n";
            return 0;
        }

        if (f(a) * fx < 0)
            b = x_mid;
        else
            a = x_mid;
    }

    std::cout << "\nMethod did not converge within " << max_iter << " iterations.\n";
    std::cout << "Last estimate: " << std::setprecision(10) << x_mid << "\n";
    return 0;
}
