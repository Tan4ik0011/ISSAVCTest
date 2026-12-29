/**
 * 17_euler_ode.cpp — Euler's Method for Ordinary Differential Equations
 *
 * Solves dy/dx = f(x, y) with initial condition y(x0) = y0.
 *
 * y_{n+1} = y_n + h * f(x_n, y_n)
 *
 * Build:     g++ -std=c++17 -Iinclude src/17_euler_ode.cpp -o 17_euler_ode
 * Run:       ./17_euler_ode
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

// dy/dx = f(x, y)
double f(double x, double y) {
    // Example: dy/dx = x + y  (exact solution: y = 2e^x - x - 1 with y(0) = 1)
    return x + y;
}

double exact(double x) {
    return 2.0 * std::exp(x) - x - 1.0;
}

int main() {
    nm::print_header("Euler's Method — ODE Initial Value Problem");

    double x0 = nm::prompt_double("Enter initial x0: ");
    double y0 = nm::prompt_double("Enter initial y0: ");
    double xf = nm::prompt_double("Enter final x (x_final): ");
    double h  = nm::prompt_double("Enter step size (h): ");

    std::cout << "\n" << std::string(78, '-') << "\n";
    std::cout << std::setw(8)  << "Step"
              << std::setw(14) << "x_n"
              << std::setw(14) << "y_n (Euler)"
              << std::setw(14) << "y_exact"
              << std::setw(14) << "Error" << "\n";
    std::cout << std::string(78, '-') << "\n";

    int steps = static_cast<int>(std::round((xf - x0) / h));
    double x = x0, y = y0;

    for (int i = 0; i <= steps; ++i) {
        double y_exact = exact(x);
        double err = std::fabs(y - y_exact);

        std::cout << std::setw(8)  << i
                  << std::setw(14) << std::fixed << std::setprecision(6) << x
                  << std::setw(14) << y
                  << std::setw(14) << y_exact
                  << std::setw(14) << std::scientific << std::setprecision(4) << err << "\n";

        y = y + h * f(x, y);
        x = x0 + (i + 1) * h;
    }

    std::cout << std::string(78, '-') << "\n";
    std::cout << "\nFinal Euler approximation: y(" << xf << ") ≈ "
              << std::fixed << std::setprecision(10) << y << "\n";
    std::cout << "Exact value:            y(" << xf << ") = " << exact(xf) << "\n";

    return 0;
}
