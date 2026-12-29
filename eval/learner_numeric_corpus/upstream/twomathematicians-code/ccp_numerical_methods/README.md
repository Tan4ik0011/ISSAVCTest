# C++ Numerical Methods Toolkit

A comprehensive collection of **20 C++ programs** implementing fundamental numerical methods, ready to build and use out of the box. Designed as a single, self-contained repository for students, engineers, and researchers.

---

## Table of Contents

- [Numerical Methods Included](#numerical-methods-included)
  - [Root Finding](#root-finding)
  - [Linear Systems](#linear-systems)
  - [Interpolation](#interpolation)
  - [Numerical Integration](#numerical-integration)
  - [Numerical Differentiation](#numerical-differentiation)
  - [Ordinary Differential Equations](#ordinary-differential-equations)
  - [Eigenvalue Problems](#eigenvalue-problems)
- [Project Structure](#project-structure)
- [Building](#building)
- [Usage](#usage)
- [Requirements](#requirements)
- [License](#license)

---

## Numerical Methods Included

### Root Finding

| # | Program | Method | Order of Convergence |
|---|---------|--------|---------------------|
| 01 | `01_bisection` | Bisection Method | Linear |
| 02 | `02_newton_raphson` | Newton-Raphson Method | Quadratic |
| 03 | `03_secant` | Secant Method | Superlinear |
| 04 | `04_false_position` | False Position (Regula Falsi) | Linear (usually faster than bisection) |

### Linear Systems

| # | Program | Method | Complexity |
|---|---------|--------|-----------|
| 05 | `05_gauss_elimination` | Gaussian Elimination (partial pivoting) | O(n³) |
| 06 | `06_lu_decomposition` | LU Decomposition (Doolittle) | O(n³) factorise, O(n²) solve |
| 07 | `07_jacobi` | Jacobi Iterative Method | O(n²) per iteration |
| 08 | `08_gauss_seidel` | Gauss-Seidel Iterative Method | O(n²) per iteration |

### Interpolation

| # | Program | Method | Notes |
|---|---------|--------|-------|
| 09 | `09_lagrange_interpolation` | Lagrange Polynomial Interpolation | Degree n polynomial |
| 10 | `10_newton_interpolation` | Newton's Divided Difference Interpolation | Incremental construction |
| 11 | `11_spline_interpolation` | Natural Cubic Spline Interpolation | Piecewise smooth fit |

### Numerical Integration

| # | Program | Method | Accuracy |
|---|---------|--------|---------|
| 12 | `12_trapezoidal` | Composite Trapezoidal Rule | O(h²) |
| 13 | `13_simpson` | Composite Simpson's 1/3 Rule | O(h⁴) |
| 14 | `14_romberg` | Romberg Integration (Richardson extrapolation) | Exponential convergence |

### Numerical Differentiation

| # | Program | Method | Accuracy |
|---|---------|--------|---------|
| 15 | `15_forward_difference` | Forward & Central Finite Differences | O(h) / O(h²) |
| 16 | `16_central_difference` | 5-Point Stencil (higher-order) | O(h⁴) |

### Ordinary Differential Equations

| # | Program | Method | Accuracy |
|---|---------|--------|---------|
| 17 | `17_euler_ode` | Euler's Method | O(h) |
| 18 | `18_rk4_ode` | 4th-Order Runge-Kutta | O(h⁴) |

### Eigenvalue Problems

| # | Program | Method | Notes |
|---|---------|--------|-------|
| 19 | `19_eigen_power` | Power Method (dominant eigenvalue) | Iterative |
| 20 | `20_eigen_qr` | QR Algorithm (all eigenvalues) | Modified Gram-Schmidt |

---

## Project Structure

```
cpp-numerical-methods/
├── CMakeLists.txt          # CMake build configuration
├── Makefile                # GNU Make build (default)
├── README.md               # This file
├── LICENSE                 # MIT License
├── .gitignore
├── include/
│   └── utils.hpp           # Shared utilities (print helpers, matrix ops)
└── src/
    ├── 01_bisection.cpp
    ├── 02_newton_raphson.cpp
    ├── 03_secant.cpp
    ├── 04_false_position.cpp
    ├── 05_gauss_elimination.cpp
    ├── 06_lu_decomposition.cpp
    ├── 07_jacobi.cpp
    ├── 08_gauss_seidel.cpp
    ├── 09_lagrange_interpolation.cpp
    ├── 10_newton_interpolation.cpp
    ├── 11_spline_interpolation.cpp
    ├── 12_trapezoidal.cpp
    ├── 13_simpson.cpp
    ├── 14_romberg.cpp
    ├── 15_forward_difference.cpp
    ├── 16_central_difference.cpp
    ├── 17_euler_ode.cpp
    ├── 18_rk4_ode.cpp
    ├── 19_eigen_power.cpp
    └── 20_eigen_qr.cpp
```

---

## Building

### Option 1: GNU Make (recommended)

```bash
# Build all 20 programs
make

# Build and run a specific method
make run METHOD=01_bisection

# List all available methods
make list

# Clean build artifacts
make clean
```

All compiled binaries are placed in the `bin/` directory.

### Option 2: CMake

```bash
# Configure
cmake -B build

# Build all
cmake --build build

# Run a specific program
./build/01_bisection
```

### Option 3: Compile individually

```bash
g++ -std=c++17 -Iinclude src/01_bisection.cpp -o 01_bisection
./01_bisection
```

---

## Usage

Each program is **interactive** — it prompts you for input values at runtime. Example with the bisection method:

```
$ ./bin/01_bisection

╔══════════════════════════════════════════════════════════════╗
║  Bisection Method — Root Finding                             ║
╚══════════════════════════════════════════════════════════════╝

Enter lower bound (a): 1
Enter upper bound (b): 2
Enter tolerance: 1e-10
Enter maximum iterations: 100

────────────────────────────────────────────────────────────────
Iter           a               b           x_mid         f(x_mid)
────────────────────────────────────────────────────────────────
       1    1.00000000    2.00000000    1.50000000   -0.12500000
       2    1.50000000    2.00000000    1.75000000    1.10937500
       ...

Converged after 34 iterations.
Root ≈ 1.5213797068
f(root) = -0.0000000003
```

Each program includes:
- **Detailed iteration tables** showing convergence progress
- **Error estimates** comparing to exact solutions (where applicable)
- **Formatted output** with consistent styling via shared `utils.hpp`

---

## Requirements

- **C++17** compatible compiler (GCC 7+, Clang 5+, MSVC 2017+)
- **GNU Make** (optional, for the Makefile build)
- **CMake 3.14+** (optional, for the CMake build)

No external libraries are required — the project is **zero-dependency** and uses only the C++ standard library.

---

## Customisation

To implement your own function, simply edit the `f()` function at the top of any source file. For example, in `01_bisection.cpp`:

```cpp
double f(double x) {
    // Change this to your own function
    return std::cos(x) - x;  // root near 0.7391
}
```

All root-finding, ODE, integration, and differentiation programs follow this pattern — the function to analyse is defined at the top and clearly labelled.

---

## License

This project is licensed under the **MIT License**. See [LICENSE](LICENSE) for details. Free to use, modify, and distribute.
