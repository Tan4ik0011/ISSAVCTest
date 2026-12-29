#include <iostream>
#include "NumLA/core.hpp"

int main() {

    // Generate an Identity Matrix
    auto I = NumLA::Matrix<double, 2, 2>::Identity();
    std::cout << "Identity Matrix I:\n" << I << "\n";

    // Initialize a 2x3 Matrix
    NumLA::Matrix<double, 2, 3> A = {{
        {1.0, 2.0, 3.0},
        {4.0, 5.0, 6.0}
    }};

    // Initialize a 3x2 Matrix
    NumLA::Matrix<double, 3, 2> B = {{
        {7.0, 8.0},
        {9.0, 10.0},
        {11.0, 12.0}
    }};

    std::cout << "Demonstrating Matrix Operations:\n\n";

    std::cout << "Matrix A:\n" << A;
    std::cout << "Rows in A: " << A.rows() << ", Columns in A: " << A.cols() << "\n\n";

    std::cout << "Matrix B:\n" << B;
    std::cout << "Rows in B: " << B.rows() << ", Columns in B: " << B.cols() << "\n\n";

    // Adding two matrices of the same size (A + A)
    auto sum = A + A; // Adding A to itself
    std::cout << "Sum of A + A:\n" << sum << "\n";

    // Subtracting two matrices of the same size (A - A)
    auto diff = A - A; // Subtracting A from itself
    std::cout << "Difference of A - A:\n" << diff << "\n";

    // Scalar multiplication of a matrix
    auto scaled_A = 2.0 * A; // Scale matrix A by 2
    std::cout << "Scaled Matrix (2.0 * A):\n" << scaled_A << "\n";

    // Multiply them (Result will be 2x2)
    auto C = A * B;
    std::cout << "Result C (A * B):\n" << C << "\n";

    // Demonstrate element access
    std::cout << "Element C(0, 1): " << C(0, 1) << "\n"; // Should output the element at first row, second column of C

    // Demonstrate modifying an element
    C(0, 1) = 42.0;
    std::cout << "Modified Result C (after changing C(0, 1) to 42.0):\n" << C << "\n";

    // Initialize a Row vector
    NumLA::RowVector<double, 3> v1 = {{4.0, 5.0, 6.0}};
    std::cout << "Row Vector v1:\n" << v1 << "\n";

    // Initialize a Column vector
    NumLA::ColVector<double, 3> v2 = {{1.0}, {2.0}, {3.0}};
    std::cout << "Column Vector v2:\n" << v2 << "\n";

    // Multiply Row vector by Column vector (Result will be a 1x1 Matrix)
    auto dot_product = v1 * v2;
    std::cout << "Dot Product (v1 * v2):\n" << dot_product << "\n";

    // Determinant of a 2x2 Matrix
    NumLA::Matrix<double, 2, 2> D = {{
        {1.0, 2.0},
        {3.0, 4.0}
    }};
    std::cout << "Matrix D:\n" << D << "\n";
    double det_D = NumLA::determinant(D);
    std::cout << "Determinant of D:\n" << det_D << "\n";

    return 0;
}