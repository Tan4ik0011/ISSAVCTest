#pragma once

#include "NumLA/core.hpp"
#include "NumLA/solvers/common.hpp"

namespace NumLA {

    /**
     * Performs Gaussian elimination with partial pivoting on the system Ax = b.
     * Partial pivoting is used to enhance numerical stability by swapping rows to ensure the pivot element is the largest in its column.
     * @param A Coefficient matrix (Dim x Dim)
     * @param b Right-hand side vector (Dim x 1)
     * @return A pair containing the row echelon form of A (or the upper triangular matrix) and the modified right-hand side vector b after elimination
     * @throws std::runtime_error if the matrix is singular or near-singular
     */
    template<typename T, std::size_t Dim>
    std::pair<Matrix<T, Dim, Dim>, ColVector<T, Dim>> perform_gaussian_elimination(Matrix<T, Dim, Dim> A, ColVector<T, Dim> b) {
        detail::forward_eliminate(A, b);

        return std::make_pair(A, b);
    }

    /**
     * Performs Gaussian elimination with partial pivoting on a square matrix A and returns the upper triangular form.
     * Partial pivoting is used to enhance numerical stability by swapping rows to ensure the pivot element is the largest in its column.
     * @param A Coefficient matrix (Dim x Dim)
     * @return Row echelon form of A (or the upper triangular matrix) after Gaussian elimination
     * @throws std::runtime_error if the matrix is singular or near-singular
     */
    template <typename T, std::size_t Dim>
    Matrix<T, Dim, Dim> perform_gaussian_elimination(Matrix<T, Dim, Dim> A) {

        ColVector<T, Dim> b; // Placeholder for the right-hand side vector

        detail::forward_eliminate(A, b);

        return A;
    }

    /**
     * Computes the elimination matrix E such that E * A = U, where U is the upper triangular form of A after Gaussian elimination.
     * This function performs Gaussian elimination on the matrix A and returns both the upper triangular matrix U and the elimination matrix E.
     * @param A Coefficient matrix (Dim x Dim)
     * @return A pair containing the upper triangular matrix U and the elimination matrix E
     * @throws std::runtime_error if the matrix is singular or near-singular
     */
    template <typename T, std::size_t Dim>
    std::pair<Matrix<T, Dim, Dim>, Matrix<T, Dim, Dim>> get_elimination_matrix(Matrix<T, Dim, Dim> A) {

        ColVector<T, Dim> b; // Placeholder for the right-hand side vector

        Matrix<T, Dim, Dim> E = detail::forward_eliminate(A, b);

        return std::make_pair(A, E);
    }

    /**
     * Solves the linear system Ax = b using Gaussian Elimination with Partial Pivoting.
     * Partial pivoting is used to enhance numerical stability by swapping rows to ensure the pivot element is the largest in its column.
     * @param A Coefficient matrix (Dim x Dim)
     * @param b Right-hand side vector (Dim x 1)
     * @return Solution vector x (Dim x 1)
     * @throws std::runtime_error if the matrix is singular or near-singular
     */
    template <typename T, std::size_t Dim>
    ColVector<T, Dim> solve_gaussian(Matrix<T, Dim, Dim> A, ColVector<T, Dim> b) {
        detail::forward_eliminate(A, b);
        return detail::back_substitute(A, b);
    }
}