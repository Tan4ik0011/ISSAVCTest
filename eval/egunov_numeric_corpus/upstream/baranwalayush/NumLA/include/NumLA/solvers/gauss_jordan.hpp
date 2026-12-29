#pragma once

#include "NumLA/core/matrix.hpp"
#include "NumLA/core/ops.hpp"
#include "NumLA/solvers/common.hpp"

namespace NumLA {

    /**
     * Solves the linear system Ax = b using Gauss-Jordan Elimination.
     * This method reduces the augmented matrix [A|b] to reduced row echelon form, allowing direct extraction of the solution vector x.
     * @param A Coefficient matrix (Dim x Dim)
     * @param b Right-hand side vector (Dim x 1)
     * @return Solution vector x (Dim x 1)
     * @throws std::runtime_error if the matrix is singular or near-singular
     */
    template <typename T, std::size_t Dim>
    ColVector<T, Dim> solve_gauss_jordan(Matrix<T, Dim, Dim> A, ColVector<T, Dim> b) {

        detail::forward_eliminate(A, b);
        detail::gauss_jordan_reduce(A, b);
        return b;
    }

    /**
     * Computes the inverse of a square matrix A using Gauss-Jordan elimination.
     * The method augments A with the identity matrix and reduces it to reduced row echelon form, resulting in the inverse of A.
     * @param A Square matrix (Dim x Dim)
     * @return Inverse of matrix A (Dim x Dim)
     * @throws std::runtime_error if the matrix is singular or near-singular
     */
    template <typename T, std::size_t Dim>
    Matrix<T, Dim, Dim> gauss_jordan_inverse(Matrix<T, Dim, Dim> A) {

        Matrix<T, Dim, Dim> I = Matrix<T, Dim, Dim>::Identity();

        detail::forward_eliminate(A, I);
        detail::gauss_jordan_reduce(A, I);

        return I;
    }
    
}
