#include "catch.hpp"
#include "NumLA/core.hpp"
#include "NumLA/solvers.hpp"
#include <iomanip>

TEST_CASE("Matrix Core Functionality", "[matrix][core][unit]") {
    
    SECTION("Default constructor initializes elements to zero") {
        NumLA::Matrix<double, 2, 2> mat;
        REQUIRE(mat(0, 0) == 0.0);
        REQUIRE(mat(0, 1) == 0.0);
        REQUIRE(mat(1, 0) == 0.0);
        REQUIRE(mat(1, 1) == 0.0);
    }

    SECTION("Initializer list constructor populates data correctly") {
        NumLA::Matrix<double, 2, 3> mat = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0}
        }};
        
        REQUIRE(mat.rows() == 2);
        REQUIRE(mat.cols() == 3);
        REQUIRE(mat(0, 0) == 1.0);
        REQUIRE(mat(0, 2) == 3.0);
        REQUIRE(mat(1, 1) == 5.0);
    }

    SECTION("Identity Factory creates a correct square identity matrix") {
        auto I = NumLA::Matrix<double, 3, 3>::Identity();
        
        REQUIRE(I(0, 0) == 1.0);
        REQUIRE(I(1, 1) == 1.0);
        REQUIRE(I(2, 2) == 1.0);
        REQUIRE(I(0, 1) == 0.0);
        REQUIRE(I(2, 0) == 0.0);
    }
}

TEST_CASE("Matrix Mathematical Operators", "[matrix][math][unit]") {

    SECTION("Matrix multiplication produces correct analytical results") {
        NumLA::Matrix<double, 2, 3> A = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0}
        }};

        NumLA::Matrix<double, 3, 2> B = {{
            {7.0, 8.0},
            {9.0, 10.0},
            {11.0, 12.0}
        }};

        // Expected analytical result:
        // C(0,0) = 1*7 + 2*9 + 3*11 = 7 + 18 + 33 = 58
        // C(0,1) = 1*8 + 2*10 + 3*12 = 8 + 20 + 36 = 64
        // C(1,0) = 4*7 + 5*9 + 6*11 = 28 + 45 + 66 = 139
        // C(1,1) = 4*8 + 5*10 + 6*12 = 32 + 50 + 72 = 154
        auto C = A * B;

        REQUIRE(C(0, 0) == 58.0);
        REQUIRE(C(0, 1) == 64.0);
        REQUIRE(C(1, 0) == 139.0);
        REQUIRE(C(1, 1) == 154.0);
    }

    SECTION("Multiplication by Identity leaves matrix unchanged") {
        NumLA::Matrix<double, 2, 2> A = {{
            {3.5, -1.2},
            {0.0, 4.8}
        }};
        auto I = NumLA::Matrix<double, 2, 2>::Identity();
        
        auto result = A * I;
        
        REQUIRE(result(0, 0) == 3.5);
        REQUIRE(result(0, 1) == -1.2);
        REQUIRE(result(1, 0) == 0.0);
        REQUIRE(result(1, 1) == 4.8);
    }

    SECTION("Matrix addition and subtraction produce correct results") {
        NumLA::Matrix<double, 2, 2> A = {{
            {1.0, 2.0},
            {3.0, 4.0}
        }};
        NumLA::Matrix<double, 2, 2> B = {{
            {5.0, 6.0},
            {7.0, 8.0}
        }};

        auto sum = A + B;
        auto diff = A - B;

        REQUIRE(sum(0, 0) == 6.0);
        REQUIRE(sum(0, 1) == 8.0);
        REQUIRE(sum(1, 0) == 10.0);
        REQUIRE(sum(1, 1) == 12.0);

        REQUIRE(diff(0, 0) == -4.0);
        REQUIRE(diff(0, 1) == -4.0);
        REQUIRE(diff(1, 0) == -4.0);
        REQUIRE(diff(1, 1) == -4.0);
    }

    SECTION("Matrix multiplication with incompatible dimensions should not compile") {
        // This section is more of a compile-time check. 
        // Uncommenting the following lines should result in a compilation error due to dimension mismatch.
        /*
        NumLA::Matrix<double, 2, 3> A;
        NumLA::Matrix<double, 4, 2> B;
        auto C = A * B; // Should not compile
        */
    }

    SECTION("Matrix addition and subtraction with incompatible dimensions should not compile") {
        // This section is more of a compile-time check. 
        // Uncommenting the following lines should result in a compilation error due to dimension mismatch.
        /*
        NumLA::Matrix<double, 2, 3> A;
        NumLA::Matrix<double, 3, 2> B;
        auto sum = A + B; // Should not compile
        auto diff = A - B; // Should not compile
        */
    }

    SECTION("Matrix Scalar multiplication produces correct results") {
        NumLA::Matrix<double, 2, 2> A = {{
            {1.0, -2.0},
            {3.0, 4.0}
        }};
        double scalar = 3.0;

        auto scaled_A1 = scalar * A;
        auto scaled_A2 = A * scalar;

        REQUIRE(scaled_A1(0, 0) == 3.0);
        REQUIRE(scaled_A1(0, 1) == -6.0);
        REQUIRE(scaled_A1(1, 0) == 9.0);
        REQUIRE(scaled_A1(1, 1) == 12.0);

        REQUIRE(scaled_A2(0, 0) == 3.0);
        REQUIRE(scaled_A2(0, 1) == -6.0);
        REQUIRE(scaled_A2(1, 0) == 9.0);
        REQUIRE(scaled_A2(1, 1) == 12.0);
    }

    SECTION("Matrix Transpose produces correct results") {
        NumLA::Matrix<double, 2, 3> A = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0}
        }};

        auto At = NumLA::transpose(A);

        REQUIRE(At.rows() == 3);
        REQUIRE(At.cols() == 2);
        REQUIRE(At(0, 0) == 1.0);
        REQUIRE(At(0, 1) == 4.0);
        REQUIRE(At(1, 0) == 2.0);
        REQUIRE(At(1, 1) == 5.0);
        REQUIRE(At(2, 0) == 3.0);
        REQUIRE(At(2, 1) == 6.0);
    }

    SECTION("Matrix Trace produces correct results for square matrices") {
        NumLA::Matrix<double, 3, 3> A = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0},
            {7.0, 8.0, 9.0}
        }};

        double tr = NumLA::trace(A);
        REQUIRE(tr == 15.0); // 1 + 5 + 9 = 15
    }

    SECTION("Matrix Trace should not compile for non-square matrices") {
        // This section is more of a compile-time check. 
        // Uncommenting the following lines should result in a compilation error due to non-square matrix.
        /*
        NumLA::Matrix<double, 2, 3> A;
        double tr = NumLA::trace(A); // Should not compile
        */
    }

    SECTION("Matrix Determinant produces correct results") {
        NumLA::Matrix<double, 2, 2> A2 = {{
            {4.0, 6.0},
            {3.0, 8.0}
        }};
        double det_A2 = NumLA::determinant(A2);
        REQUIRE(det_A2 == 14.0); // 4*8 - 6*3 = 32 - 18 = 14

        NumLA::Matrix<double, 3, 3> A3 = {{
            {6.0, 1.0, 1.0},
            {4.0, -2.0, 5.0},
            {2.0, 8.0, 7.0}
        }};
        double det_A3 = NumLA::determinant(A3);
        REQUIRE(det_A3 == -306.0); // Calculated manually

        NumLA::Matrix<double, 6, 6> A6 = {{
            {1.0, 3.0, 18.0, 23.0, 1.0, 2.0},
            {2.0, 432.0, 23.0, 12.0, 35.0, 132.0},
            {123.0, 2.0, 1.0, 234.0, 11.0, 1.0},
            {1.0, 2.0, 3.0, 44.0, 5.0, 69.0},
            {6.0, 53.0, 4.0, 3.0, 2.0, 1.0},
            {19.0, 1.0, 111.0, 1.0, 11.0, 1.0}
        }}; 

        double det_A6 = NumLA::determinant(A6);
        REQUIRE(det_A6 == 19684545198.0); // Calculated manually

        NumLA::Matrix<double, 5, 5> A5 = {{
            {1.0, 2.0, 3.0, 4.0, 5.0},
            {6.0, 7.0, 8.0, 9.0, 10.0},
            {11.0, 12.0, 13.0, 14.0, 15.0},
            {16.0, 17.0, 18.0, 19.0, 20.0},
            {21.0, 22.0, 23.0, 24.0, 25.0}
        }};

        double det_A5 = NumLA::determinant(A5);
        REQUIRE(det_A5 == 0.0); // This matrix is singular, determinant should be zero
    }
}