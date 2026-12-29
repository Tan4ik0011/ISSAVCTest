#pragma once

#include "NumLA/core/matrix.hpp"
#include "NumLA/core/ops.hpp"

namespace NumLA {
    
    namespace detail {

        template <typename T, std::size_t Dim, std::size_t Cols>
        Matrix<T, Dim, Dim> forward_eliminate(Matrix<T, Dim, Dim>& A, Matrix<T, Dim, Cols>& B) {
            Matrix<T, Dim, Dim>E = Matrix<T, Dim, Dim>::Identity();
            for (std::size_t i = 0; i < Dim; ++i) {
                std::size_t max_row = i;
                for (std::size_t r = i + 1; r < Dim; ++r) {
                    if (std::abs(A(r, i)) > std::abs(A(max_row, i))) {
                        max_row = r;
                    }
                }

                if (max_row != i) {
                    for (std::size_t c = 0; c < Dim; ++c) {
                        std::swap(A(i, c), A(max_row, c));
                        std::swap(E(i, c), E(max_row, c));
                    }
                    for (std::size_t c = 0; c < Cols; ++c) {
                        std::swap(B(i, c), B(max_row, c));
                    }
                }

                if (std::abs(A(i, i)) < 1e-12) {
                    throw std::runtime_error("Matrix is singular or near-singular. Cannot solve.");
                }

                for (std::size_t r = i + 1; r < Dim; ++r) {
                    const T factor = A(r, i) / A(i, i);
                    
                    for (std::size_t c = 0; c < Dim; ++c) {
                        E(r, c) -= factor * E(i, c);
                    }
                    
                    A(r, i) = 0; // Explicitly set to zero for numerical stability

                    for (std::size_t c = i + 1; c < Dim; ++c) {
                        A(r, c) -= factor * A(i, c);
                    }
                    for (std::size_t c = 0; c < Cols; ++c) {
                        B(r, c) -= factor * B(i, c);
                    }
                }
            }
            return E;
        }

        template <typename T, std::size_t Dim>
        ColVector<T, Dim> back_substitute(const Matrix<T, Dim, Dim>& A, const ColVector<T, Dim>& b) {
            ColVector<T, Dim> x;

            for (int i = static_cast<int>(Dim) - 1; i >= 0; --i) {
                T sum = 0;
                for (std::size_t j = static_cast<std::size_t>(i) + 1; j < Dim; ++j) {
                    sum += A(static_cast<std::size_t>(i), j) * x(j, 0);
                }
                x(static_cast<std::size_t>(i), 0) = (b(static_cast<std::size_t>(i), 0) - sum) / A(static_cast<std::size_t>(i), i);
            }

            return x;
        }

        template <typename T, std::size_t Dim, std::size_t Cols>
        void gauss_jordan_reduce(Matrix<T, Dim, Dim>& A, Matrix<T, Dim, Cols>& B) {
            for (int i = static_cast<int>(Dim) - 1; i >= 0; --i) {
                const T pivot = A(i, i);
                for (std::size_t j = 0; j < Dim; ++j) {
                    A(i, j) /= pivot;
                }
                for (std::size_t j = 0; j < Cols; ++j) {
                    B(i, j) /= pivot;
                }

                for (int r = i-1; r >= 0; --r) {
                    const T factor = A(r, i);
                    for (std::size_t c = i; c < Dim; ++c) {
                        A(r, c) -= factor * A(i, c);
                    }
                    for (std::size_t c = 0; c < Cols; ++c) {
                        B(r, c) -= factor * B(i, c);
                    }
                }
            }
        }

    }
}