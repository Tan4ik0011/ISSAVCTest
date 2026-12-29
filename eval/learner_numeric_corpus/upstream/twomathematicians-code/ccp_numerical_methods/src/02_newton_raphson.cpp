/**
 * 02_newton_raphson.cpp — Newton-Raphson Method for Root Finding
 *
 * Iteratively refines a guess using the tangent line at each point.
 * Converges quadratically near simple roots.
 *
 * Formula:  x_{n+1} = x_n - f(x_n) / f'(x_n)
 *
 * Build:     g++ -std=c++17 -Iinclude src/02_newton_raphson.cpp -o 02_newton_raphson
 * Run:       ./02_newton_raphson
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

double f(double x) {
    // Example: f(x) = x^3 - x - 2  (root near 1.5214)
    return x * x * x - x - 2.0;
}

double df(double x) {
    // f'(x) = 3x^2 - 1
    return 3.0 * x * x - 1.0;
}

int main() {
    nm::print_header("Newton-Raphson Method — Root Finding");

    double x0   = nm::prompt_double("Enter initial guess (x0): ");
    double tol   = nm::prompt_double("Enter tolerance: ");
    int max_iter = nm::prompt_int("Enter maximum iterations: ");

    std::cout << "\n" << std::string(72, '-') << "\n";
    std::cout << std::setw(8)  << "Iter"
              << std::setw(16) << "x_n"
              << std::setw(16) << "f(x_n)"
              << std::setw(16) << "f'(x_n)"
              << std::setw(16) << "dx" << "\n";
    std::cout << std::string(72, '-') << "\n";

    double x = x0;
    for (int i = 0; i < max_iter; ++i) {
        double fx  = f(x);
        double dfx = df(x);

        if (std::fabs(dfx) < 1e-14) {
            std::cerr << "\nDerivative is zero — method cannot continue.\n";
            return 1;
        }

        double dx = fx / dfx;
        double x_new = x - dx;

        std::cout << std::setw(8)  << i + 1
                  << std::setw(16) << std::fixed << std::setprecision(8) << x
                  << std::setw(16) << fx
                  << std::setw(16) << dfx
                  << std::setw(16) << dx << "\n";

        if (std::fabs(dx) < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << i + 1 << " iterations.\n";
            std::cout << "Root ≈ " << std::setprecision(10) << x_new << "\n";
            std::cout << "f(root) = " << f(x_new) << "\n";
            return 0;
        }

        x = x_new;
    }

    std::cout << "\nMethod did not converge within " << max_iter << " iterations.\n";
    return 0;
}
