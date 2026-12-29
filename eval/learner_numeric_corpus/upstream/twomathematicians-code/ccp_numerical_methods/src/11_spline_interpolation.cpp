/**
 * 11_spline_interpolation.cpp — Natural Cubic Spline Interpolation
 *
 * Fits a smooth piecewise cubic polynomial through n+1 data points.
 * "Natural" boundary condition: second derivative = 0 at both endpoints.
 * Solves a tridiagonal system for the second derivatives M[i].
 *
 * S_i(x) = M_i*(x_{i+1}-x)^3/(6h) + M_{i+1}*(x-x_i)^3/(6h)
 *        + (y_i/h - M_i*h/6)*(x_{i+1}-x) + (y_{i+1}/h - M_{i+1}*h/6)*(x-x_i)
 *
 * Build:     g++ -std=c++17 -Iinclude src/11_spline_interpolation.cpp -o 11_spline_interpolation
 * Run:       ./11_spline_interpolation
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

int main() {
    nm::print_header("Natural Cubic Spline Interpolation");

    int n = nm::prompt_int("Enter number of data points: ");

    std::vector<double> X(n), Y(n);
    std::cout << "\nEnter data points (x, y), sorted by x:\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  Point " << i << " — x: ";
        std::cin >> X[i];
        std::cout << "            y: ";
        std::cin >> Y[i];
    }

    double xval = nm::prompt_double("\nEnter value to interpolate at (x): ");

    int m = n - 1; // number of intervals
    std::vector<double> h(m);
    for (int i = 0; i < m; ++i)
        h[i] = X[i + 1] - X[i];

    // ── Solve tridiagonal system for second derivatives ──
    std::vector<double> alpha(m, 0.0);
    for (int i = 1; i < m; ++i)
        alpha[i] = 3.0 / h[i] * (Y[i + 1] - Y[i]) - 3.0 / h[i - 1] * (Y[i] - Y[i - 1]);

    std::vector<double> l(n, 0.0), mu(n, 0.0), z(n, 0.0);
    l[0] = 1.0;

    for (int i = 1; i < m; ++i) {
        l[i]  = 2.0 * (X[i + 1] - X[i - 1]) - h[i - 1] * mu[i - 1];
        mu[i] = h[i] / l[i];
        z[i]  = (alpha[i] - h[i - 1] * z[i - 1]) / l[i];
    }

    l[m] = 1.0;

    std::vector<double> c(n, 0.0), b(m, 0.0), d(m, 0.0);
    for (int j = m - 1; j >= 0; --j) {
        c[j] = z[j] - mu[j] * c[j + 1];
        b[j] = (Y[j + 1] - Y[j]) / h[j] - h[j] * (c[j + 1] + 2.0 * c[j]) / 3.0;
        d[j] = (c[j + 1] - c[j]) / (3.0 * h[j]);
    }

    // Display spline coefficients
    std::cout << "\nSpline coefficients (S_i(x) = a + b(x-xi) + c(x-xi)^2 + d(x-xi)^3):\n";
    for (int i = 0; i < m; ++i) {
        std::cout << "  S" << i << " on [" << X[i] << ", " << X[i + 1] << "]:\n"
                  << "    a=" << std::fixed << std::setprecision(6) << Y[i]
                  << "  b=" << b[i] << "  c=" << c[i] << "  d=" << d[i] << "\n";
    }

    // ── Evaluate spline at xval ──
    // Find the correct interval
    int idx = 0;
    for (int i = 0; i < m; ++i) {
        if (xval >= X[i] && xval <= X[i + 1]) { idx = i; break; }
    }
    if (xval >= X[m]) idx = m - 1;

    double dx = xval - X[idx];
    double result = Y[idx] + b[idx] * dx + c[idx] * dx * dx + d[idx] * dx * dx * dx;

    nm::print_separator();
    std::cout << "S(" << xval << ") = " << std::setprecision(10) << result << "\n";

    return 0;
}
