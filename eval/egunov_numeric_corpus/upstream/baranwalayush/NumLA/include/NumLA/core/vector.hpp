#pragma once

#include "NumLA/core/matrix.hpp"

namespace NumLA {

    // Vector Type Aliases
    // Column vector: Dim rows, 1 column (dim*1)
    template <typename T, std::size_t Dim>
    using ColVector = Matrix<T, Dim, 1>;

    // Row vector: 1 row, Dim columns (1*dim)
    template <typename T, std::size_t Dim>
    using RowVector = Matrix<T, 1, Dim>;
    
}