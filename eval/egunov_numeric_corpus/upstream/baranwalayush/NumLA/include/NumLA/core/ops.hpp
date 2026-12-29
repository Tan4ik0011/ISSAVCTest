#pragma once
#include "NumLA/core/matrix.hpp"
#include "NumLA/core/helper.hpp"
#include "NumLA/solvers/gaussian.hpp"
#include <iostream>

namespace NumLA {
    // Matrix Multiplication
    template <typename T, std::size_t R1, std::size_t C1, std::size_t C2>
    Matrix<T, R1, C2> operator*(const Matrix<T, R1, C1>& lhs, const Matrix<T, C1, C2>& rhs) {
        Matrix<T, R1, C2> result; // Zero-initialized by default

        for (std::size_t i = 0; i < R1; ++i) {
            for (std::size_t k = 0; k < C1; ++k) {
                T factor = lhs(i, k);
                for (std::size_t j = 0; j < C2; ++j) {
                    result(i, j) += factor * rhs(k, j);
                }
            }
        }
            return result;
    }

    // Stream Output Operator
    template <typename T, std::size_t Rows, std::size_t Cols>
    std::ostream& operator<<(std::ostream& os, const Matrix<T, Rows, Cols>& matrix) {
        for (std::size_t i = 0; i < Rows; ++i) {
            os << "[ ";
            for (std::size_t j = 0; j < Cols; ++j) {
                os << matrix(i, j) << (j + 1 < Cols ? ", " : " ");
            }
            os << "]\n";
        }
        return os;
    }

    // Matrix Addition
    template <typename T, std::size_t Rows, std::size_t Cols>
    Matrix<T, Rows, Cols> operator+(const Matrix<T, Rows, Cols>& lhs, const Matrix<T, Rows, Cols>& rhs) {
        Matrix<T, Rows, Cols> result;
        for (std::size_t i = 0; i < Rows; ++i) {
            for (std::size_t j = 0; j < Cols; ++j) {
                result(i, j) = lhs(i, j) + rhs(i, j);
            }
        }
        return result;
    }

    // Matrix Subtraction
    template <typename T, std::size_t Rows, std::size_t Cols>
    Matrix<T, Rows, Cols> operator-(const Matrix<T, Rows, Cols>& lhs, const Matrix<T, Rows, Cols>& rhs) {
        Matrix<T, Rows, Cols> result;
        for (std::size_t i = 0; i < Rows; ++i) {
            for (std::size_t j = 0; j < Cols; ++j) {
                result(i, j) = lhs(i, j) - rhs(i, j);
            }
        }
        return result;
    }

    // Scalar Multiplication (Scalar * Matrix)
    template<typename T, std::size_t Rows, std::size_t Cols>
    Matrix<T, Rows, Cols> operator*(const T& scalar, const Matrix<T, Rows, Cols>& matrix) {
        Matrix<T, Rows, Cols> result;
        for (std::size_t i = 0; i < Rows; ++i) {
            for (std::size_t j = 0; j < Cols; ++j) {
                result(i, j) = matrix(i, j) * scalar;
            }
        }
        return result;
    }

    // Scalar Multiplication (Matrix * Scalar)
    template<typename T, std::size_t Rows, std::size_t Cols>
    Matrix<T, Rows, Cols> operator*(const Matrix<T, Rows, Cols>& matrix, const T& scalar) {
        return scalar * matrix;
    }

    // Transpose of a Matrix
    template <typename T, std::size_t Rows, std::size_t Cols>
    Matrix<T, Cols, Rows> transpose(const Matrix<T, Rows, Cols>& matrix) {
        Matrix<T, Cols, Rows> result;
        for (std::size_t i = 0; i < Rows; ++i) {
            for (std::size_t j = 0; j < Cols; ++j) {
                result(j, i) = matrix(i, j);
            }
        }
        return result;
    }

    // Trace of a Matrix (only for square matrices)
    template <typename T, std::size_t N>
    T trace(const Matrix<T, N, N>& matrix) {
        T sum = static_cast<T>(0);
        for (std::size_t i = 0; i < N; ++i) {
            sum += matrix(i, i);
        }
        return sum;
    }

    // Determinant of a Matrix (only for square matrices)
    template <typename T, std::size_t N>
    T determinant(const Matrix<T, N, N>& matrix) {
        // if constexpr (N == 1) {
        //     return matrix(0, 0);
        // } else if constexpr (N == 2) {
        //     return matrix(0, 0) * matrix(1, 1) - matrix(0, 1) * matrix(1, 0);
        // } else {
        //     T det = static_cast<T>(0);
        //     for (std::size_t j = 0; j < N; ++j) {
        //         Matrix<T, N - 1, N - 1> submatrix;
        //         for (std::size_t sub_i = 1; sub_i < N; ++sub_i) {
        //             std::size_t sub_j_index = 0;
        //             for (std::size_t sub_j = 0; sub_j < N; ++sub_j) {
        //                 if (sub_j == j) continue;
        //                 submatrix(sub_i - 1, sub_j_index) = matrix(sub_i, sub_j);
        //                 ++sub_j_index;
        //             }
        //         }

        //         T term = matrix(0, j) * determinant(submatrix);
        //         if (j % 2 == 0) {
        //             det += term;
        //         } else {
        //             det -= term;
        //         }
        //     }
        //     return det;
        // }

        if constexpr (N == 0) {
            return static_cast<T>(1);
        } else if constexpr (N == 1) {
            return matrix(0, 0);
        } else if constexpr (N == 2) {
            return matrix(0, 0) * matrix(1, 1) - matrix(0, 1) * matrix(1, 0);
        } else {
            try {
                auto [U, E] = NumLA::get_elimination_matrix(matrix);

                double det_E = compute_elimination_matrix_det<N>(E);

                double det_U = 1.0;
                for (size_t i = 0; i < N; ++i) {
                    det_U *= U(i, i);
                }
                // Since E * A = U  =>  det(E) * det(A) = det(U)
                // Because det(E) is +1 or -1: det(A) = det(E) * det(U)
                double det_A = det_E * det_U;
                return static_cast<T>(det_A);

            } catch (const std::exception& e) {
                return static_cast<T>(0); // Singular or Near-singular matrix, determinant is zero
            }

            return static_cast<T>(0); // Fallback, should never reach here
        }
    }

}

