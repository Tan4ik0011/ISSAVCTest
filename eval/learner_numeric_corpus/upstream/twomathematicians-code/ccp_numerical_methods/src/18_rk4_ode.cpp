/**
 * 18_rk4_ode.cpp — 4th-Order Runge-Kutta Method for ODEs
 *
 * The gold standard for single-step ODE solvers, achieving O(h^4) accuracy:
 *
 * k1 = h * f(x_n, y_n)
 * k2 = h * f(x_n + h/2, y_n + k1/2)
 * k3 = h * f(x_n + h/2, y_n + k2/2)
 * k4 = h * f(x_n + h,   y_n + k3)
 * y_{n+1} = y_n + (k1 + 2k2 + 2k3 + k4) / 6
 *
 * Build:     g++ -std=c++17 -Iinclude src/18_rk4_ode.cpp -o 18_rk4_ode
 * Run:       ./18_rk4_ode
 */

#include "utils.hpp"
#include <iostream>
#include <cmath>
#include <iomanip>

// dy/dx = f(x, y)
double f(double x, double y) {
    // Example: dy/dx = x + y  (exact: y = 2e^x - x - 1 with y(0) = 1)
    return x + y;
}

double exact(double x) {
    return 2.0 * std::exp(x) - x - 1.0;
}

int main() {
    nm::print_header("4th-Order Runge-Kutta Method — ODE Solver");

    double x0 = nm::prompt_double("Enter initial x0: ");
    double y0 = nm::prompt_double("Enter initial y0: ");
    double xf = nm::prompt_double("Enter final x (x_final): ");
    double h  = nm::prompt_double("Enter step size (h): ");

    std::cout << "\n" << std::string(78, '-') << "\n";
    std::cout << std::setw(8)  << "Step"
              << std::setw(14) << "x_n"
              << std::setw(14) << "y_n (RK4)"
              << std::setw(14) << "y_exact"
              << std::setw(14) << "Error"
              << std::setw(20) << "k values" << "\n";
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

        double k1 = h * f(x, y);
        double k2 = h * f(x + h / 2.0, y + k1 / 2.0);
        double k3 = h * f(x + h / 2.0, y + k2 / 2.0);
        double k4 = h * f(x + h,       y + k3);

        y = y + (k1 + 2.0 * k2 + 2.0 * k3 + k4) / 6.0;
        x = x0 + (i + 1) * h;
    }

    std::cout << std::string(78, '-') << "\n";
    std::cout << "\nFinal RK4 approximation: y(" << xf << ") ≈ "
              << std::fixed << std::setprecision(10) << y << "\n";
    std::cout << "Exact value:             y(" << xf << ") = " << exact(xf) << "\n";

    return 0;
}
