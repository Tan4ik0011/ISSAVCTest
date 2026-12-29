/**
 * 04_false_position.cpp — False Position (Regula Falsi) Method
 *
 * Similar to bisection but uses a linear interpolation chord between the
 * endpoints to guess the root, generally converging faster.
 *
 * Formula:  x = (a*f(b) - b*f(a)) / (f(b) - f(a))
 *
 * Build:     g++ -std=c++17 -Iinclude src/04_false_position.cpp -o 04_false_position
 * Run:       ./04_false_position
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
    nm::print_header("False Position (Regula Falsi) Method — Root Finding");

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
              << std::setw(16) << "x"
              << std::setw(16) << "f(x)" << "\n";
    std::cout << std::string(72, '-') << "\n";

    double fa = f(a);
    double fb = f(b);

    for (int i = 0; i < max_iter; ++i) {
        double x  = (a * fb - b * fa) / (fb - fa);
        double fx = f(x);

        std::cout << std::setw(8)  << i + 1
                  << std::setw(16) << std::fixed << std::setprecision(8) << a
                  << std::setw(16) << b
                  << std::setw(16) << x
                  << std::setw(16) << fx << "\n";

        if (std::fabs(fx) < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << i + 1 << " iterations.\n";
            std::cout << "Root ≈ " << std::setprecision(10) << x << "\n";
            std::cout << "f(root) = " << f(x) << "\n";
            return 0;
        }

        if (fa * fx < 0) {
            b  = x;
            fb = fx;
        } else {
            a  = x;
            fa = fx;
        }
    }

    std::cout << "\nMethod did not converge within " << max_iter << " iterations.\n";
    return 0;
}
