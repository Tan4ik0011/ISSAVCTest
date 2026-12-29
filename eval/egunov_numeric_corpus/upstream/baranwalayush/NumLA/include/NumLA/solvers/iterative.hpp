#pragma once

#include <iostream>
#include "NumLA/core/matrix.hpp"
#include "NumLA/core/ops.hpp"
#include "NumLA/solvers/common.hpp"

namespace NumLA {
    /**
     * Performs the Jacobi iteration to solve the linear system Ax = b.
     * @param A Coefficient matrix (Dim x Dim)
     * @param b Right-hand side vector (Dim x 1)
     * @param x Initial guess for the solution vector (Dim x 1)
     * @param max_iterations Maximum number of iterations, default is 1000
     * @param tolerance Convergence tolerance, default is 1e-12
     * @param print_progress If true, prints the progress of the iterations (default is false)
     * @return Solution vector x (Dim x 1)
     * @throws std::runtime_error if the matrix A has a zero diagonal element.
     */
    template <typename T, std::size_t Dim>
    ColVector<T, Dim> jacobi_iteration(Matrix<T, Dim, Dim> A, ColVector<T, Dim> b, ColVector<T, Dim> x, std::size_t max_iterations = 1000, T tolerance = T(1e-12), bool print_progress = false) {
        
        ColVector<T, Dim> x_new = x;

        for (std::size_t i = 0; i < Dim; ++i) {
            if (A(i, i) == T(0)) {
                throw std::runtime_error("Jacobi iteration failed: Matrix A has a zero diagonal element at row " + std::to_string(i) + ". The method requires non-zero diagonal elements.");
            }
        }

        for (std::size_t k = 0; k < max_iterations; ++k) {
            T max_diff = 0; 

            for (std::size_t i = 0; i < Dim; ++i) {

                T sum = 0;
                for (std::size_t j = 0; j < Dim; ++j) {
                    if (i != j) {
                        sum += A(i, j) * x(j, 0);
                    }
                }
                
                x_new(i, 0) = (b(i, 0) - sum) / A(i, i);

                T diff = std::abs(x_new(i, 0) - x(i, 0));
                if (diff > max_diff) {
                    max_diff = diff;
                }
            }

            x = x_new;
            if (print_progress) {
                std::cout << "Iteration " << k + 1 << ": max_diff = " << max_diff << std::endl;
            }

            if (max_diff < tolerance) {
                if(print_progress) {
                    std::cout << "Jacobi iteration converged in " << k + 1 << " iterations.\n";
                }
                break;
            }
        }

        return x;

    }


    /**
     * Performs Gauss-Seidel Iteration to solve the linear system Ax = b
     * @param A Coefficient matrix (Dim x Dim)
     * @param b Right-hand side vector (Dim x 1)
     * @param x Initial guess for the solution vector (Dim x 1)
     * @param max_iterations Maximum number of iterations, default is 1000
     * @param tolerance Convergence tolerance, default is 1e-12
     * @param print_progress If true, prints the progress of the iterations (default is false)
     * @return Solution vector x (Dim x 1)
     * @throws std::runtime_error if the matrix A has a zero diagonal element.
     */
    template<typename T, std::size_t Dim>
    ColVector<T, Dim> gauss_seidel_solve(Matrix<T, Dim, Dim> A, ColVector<T, Dim> b, ColVector<T, Dim> x, std::size_t max_iterations = 1000, T tolerance = T(1e-12), bool print_progress = false) {

        ColVector<T, Dim> x_new = x;

        for (std::size_t i = 0; i < Dim; ++i) {
            if (A(i, i) == T(0)) {
                throw std::runtime_error("Gauss-Seidel iteration failed: Matrix A has a zero diagonal element at row " + std::to_string(i) + ". The method requires non-zero diagonal elements.");
            }
        }

        for (std::size_t k = 0; k < max_iterations; ++k) {
            T max_diff = 0; 

            for (std::size_t i = 0; i < Dim; ++i) {

                T sum = 0;

                for (std::size_t j = 0; j < i; ++j) {
                    sum += A(i, j) * x_new(j, 0);
                }

                for (std::size_t j = i + 1; j < Dim; ++j) {
                    sum += A(i, j) * x(j, 0);
                }
                
                x_new(i, 0) = (b(i, 0) - sum) / A(i, i);

                T diff = std::abs(x_new(i, 0) - x(i, 0));
                if (diff > max_diff) {
                    max_diff = diff;
                }
            }

            x = x_new;
            if (print_progress) {
                std::cout << "Iteration " << k + 1 << ": max_diff = " << max_diff << std::endl;
            }

            if (max_diff < tolerance) {
                if(print_progress) {
                    std::cout << "Gauss-Seidel iteration converged in " << k + 1 << " iterations.\n";
                }
                break;
            }
        }

        return x;


    }

}