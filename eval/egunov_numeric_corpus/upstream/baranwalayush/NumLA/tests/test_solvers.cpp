#include "catch.hpp"
#include "NumLA/core.hpp"
#include "NumLA/solvers.hpp"

TEST_CASE("Gaussian elimination: forward elimination transforms A and b correctly", "[algorithms][gaussian_elimination][unit][integration]")
{

    SECTION("Perform Gaussian elimination on a simple 2x2 system")
    {
        NumLA::Matrix<double, 2, 2> A = {{{2.0, 1.0},
                                          {1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {8.0},
            {13.0}};

        auto [U, modified_b] = NumLA::perform_gaussian_elimination(A, b);

        // Check that U is upper triangular
        REQUIRE(U(1, 0) == Approx(0.0));

        // Check that the modified b is correct
        REQUIRE(modified_b(0, 0) == Approx(8.0));
        REQUIRE(modified_b(1, 0) == Approx(9.0));
    }

    SECTION("Perform Gaussian elimination on a 3x3 system")
    {
        NumLA::Matrix<double, 3, 3> A = {{{0.0, 2.0, 1.0},
                                          {1.0, 1.0, 1.0},
                                          {2.0, 1.0, 0.0}}};

        NumLA::ColVector<double, 3> b = {
            {4.0},
            {6.0},
            {5.0}};

        auto [U, modified_b] = NumLA::perform_gaussian_elimination(A, b);

        // Check that U is upper triangular
        REQUIRE(U(1, 0) == Approx(0));
        REQUIRE(U(2, 0) == Approx(0));
        REQUIRE(U(2, 1) == Approx(0));

        // Check that the modified b is correct
        REQUIRE(modified_b(0, 0) == Approx(5.0));
        REQUIRE(modified_b(1, 0) == Approx(4.0));
        REQUIRE(modified_b(2, 0) == Approx(2.5));
    }

    SECTION("Perform Gaussian elimination on a 3x3 system")
    {
        NumLA::Matrix<double, 3, 3> A = {{{0.0, 2.0, 1.0},
                                          {1.0, 1.0, 1.0},
                                          {2.0, 1.0, 0.0}}};

        auto U = NumLA::perform_gaussian_elimination(A);

        // Check that U is upper triangular
        REQUIRE(U(1, 0) == Approx(0));
        REQUIRE(U(2, 0) == Approx(0));
        REQUIRE(U(2, 1) == Approx(0));
    }

    SECTION("Check that a singular matrix throws an exception")
    {
        // A matrix where the third row is a linear combination of the first two
        NumLA::Matrix<double, 3, 3> singular_A = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0},
            {5.0, 7.0, 9.0} // Row 1 + Row 2
        }};

        NumLA::ColVector<double, 3> b = {
            {1.0},
            {2.0},
            {3.0}};

        REQUIRE_THROWS_AS(NumLA::perform_gaussian_elimination(singular_A, b), std::runtime_error);
    }
}

TEST_CASE("Gaussian elimination solver: solves Ax = b using forward/back substitution", "[algorithms][gaussian_elimination][solver][unit][integration]")
{

    SECTION("Identity matrix as the coefficient matrix with a simple right-hand side vector")
    {
        auto A = NumLA::Matrix<double, 3, 3>::Identity();
        NumLA::ColVector<double, 3> b = {
            {3.0},
            {5.0},
            {2.0}};

        auto x = NumLA::solve_gaussian(A, b);

        auto A_dashed = A * x;

        REQUIRE(A_dashed(0, 0) == 3.0);
        REQUIRE(A_dashed(1, 0) == 5.0);
        REQUIRE(A_dashed(2, 0) == 2.0);
    }

    SECTION("Solve a standard 3x3 non-singular system")
    {
        NumLA::Matrix<double, 3, 3> A = {{{2.0, 1.0, -1.0},
                                          {-3.0, -1.0, 2.0},
                                          {-2.0, 1.0, 2.0}}};

        NumLA::ColVector<double, 3> b = {
            {8.0},
            {-11.0},
            {-3.0}};

        // Analytical solution is x = 2, y = 3, z = -1
        auto x = NumLA::solve_gaussian(A, b);

        REQUIRE(x(0, 0) == Approx(2.0));
        REQUIRE(x(1, 0) == Approx(3.0));
        REQUIRE(x(2, 0) == Approx(-1.0));
    }

    SECTION("Check that a singular matrix throws an exception")
    {
        // A matrix where the third row is a linear combination of the first two
        NumLA::Matrix<double, 3, 3> singular_A = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0},
            {5.0, 7.0, 9.0} // Row 1 + Row 2
        }};

        NumLA::ColVector<double, 3> b = {
            {1.0},
            {2.0},
            {3.0}};

        REQUIRE_THROWS_AS(NumLA::solve_gaussian(singular_A, b), std::runtime_error);
    }
}

TEST_CASE("Gauss-Jordan solver: computes solution via row-reduction to reduced echelon form", "[algorithms][gauss_jordan][solver][unit][integration]")
{

    SECTION("Identity matrix as the coefficient matrix with a simple right-hand side vector")
    {
        auto A = NumLA::Matrix<double, 3, 3>::Identity();
        NumLA::ColVector<double, 3> b = {
            {3.0},
            {5.0},
            {2.0}};

        auto x = NumLA::solve_gauss_jordan(A, b);

        auto A_dashed = A * x;

        REQUIRE(A_dashed(0, 0) == 3.0);
        REQUIRE(A_dashed(1, 0) == 5.0);
        REQUIRE(A_dashed(2, 0) == 2.0);
    }

    SECTION("Solve a standard 3x3 non-singular system")
    {
        NumLA::Matrix<double, 3, 3> A = {{{2.0, 1.0, -1.0},
                                          {-3.0, -1.0, 2.0},
                                          {-2.0, 1.0, 2.0}}};

        NumLA::ColVector<double, 3> b = {
            {8.0},
            {-11.0},
            {-3.0}};

        // Analytical solution is x = 2, y = 3, z = -1
        auto x = NumLA::solve_gauss_jordan(A, b);

        REQUIRE(x(0, 0) == Approx(2.0));
        REQUIRE(x(1, 0) == Approx(3.0));
        REQUIRE(x(2, 0) == Approx(-1.0));
    }

    SECTION("Check that a singular matrix throws an exception")
    {
        // A matrix where the third row is a linear combination of the first two
        NumLA::Matrix<double, 3, 3> singular_A = {{
            {1.0, 2.0, 3.0},
            {4.0, 5.0, 6.0},
            {5.0, 7.0, 9.0} // Row 1 + Row 2
        }};

        NumLA::ColVector<double, 3> b = {
            {1.0},
            {2.0},
            {3.0}};

        REQUIRE_THROWS_AS(NumLA::solve_gauss_jordan(singular_A, b), std::runtime_error);
    }

    SECTION("Compute the inverse of a non-singular matrix")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, 7.0},
                                          {2.0, 6.0}}};

        auto A_inv = NumLA::gauss_jordan_inverse(A);

        // The expected inverse is:
        // [ 0.6, -0.7 ]
        // [-0.2,  0.4 ]
        REQUIRE(A_inv(0, 0) == Approx(0.6));
        REQUIRE(A_inv(0, 1) == Approx(-0.7));
        REQUIRE(A_inv(1, 0) == Approx(-0.2));
        REQUIRE(A_inv(1, 1) == Approx(0.4));

        // Verify that A * A_inv is the identity matrix
        auto I = A * A_inv;
        REQUIRE(I(0, 0) == Approx(1.0));
        REQUIRE(I(0, 1) == Approx(0.0));
        REQUIRE(I(1, 0) == Approx(0.0));
        REQUIRE(I(1, 1) == Approx(1.0));
    }
}

TEST_CASE("Jacobi Iteration: solves Ax = b iteratively", "[algorithms][jacobi_iteration][iterative][solver][unit][integration]")
{
    SECTION("Solve a simple 2x2 system")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {-9.0},
            {16.0}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        auto x = NumLA::jacobi_iteration(A, b, x0, 100, 1e-6);

        // The expected solution is approximately:
        // x ≈ [-1.0, 5.0]
        REQUIRE(x(0, 0) == Approx(-1.0).epsilon(1e-6));
        REQUIRE(x(1, 0) == Approx(5.0).epsilon(1e-6));
    }

    SECTION("Solve a 2x2 system with high precision requirements")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {15.57823423424789},
            {-78.8934789778678952343}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        auto x = NumLA::jacobi_iteration(A, b, x0, 100, 1e-20);

        auto verification = A * x;

        REQUIRE(verification(0, 0) == Approx(15.57823423424789).epsilon(1e-20));
        REQUIRE(verification(1, 0) == Approx(-78.8934789778678952343).epsilon(1e-20));
    }

    SECTION("Solve with default parameters for max_iterations and tolerance")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {15.57823423424789},
            {-78.8934789778678952343}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        auto x = NumLA::jacobi_iteration(A, b, x0);

        auto verification = A * x;

        REQUIRE(verification(0, 0) == Approx(15.57823423424789).epsilon(1e-12));
        REQUIRE(verification(1, 0) == Approx(-78.8934789778678952343).epsilon(1e-12));
    }

    SECTION("Check that solver do not converge with small max_iteration")
    {
        NumLA::Matrix<double, 3, 3> A = {{{4.0, -1.0, 0.0},
                                          {-1.0, 4.0, -1.0},
                                          {0.0, -1.0, 3.0}}};

        NumLA::ColVector<double, 3> b = {
            {15.234523},
            {10.2345},
            {10.234523}
        };    

        NumLA::ColVector<double, 3> x0 = {
            {0.0},
            {0.0},
            {0.0}
        };

        auto x = NumLA::jacobi_iteration(A, b, x0, 5, 1e-6);

        auto verification = A * x;

        // std::cout << "Verification (A * x):\n" << verification << "\n";

        REQUIRE(verification(0, 0) != Approx(15.234523).epsilon(1e-6));
        REQUIRE(verification(1, 0) != Approx(10.2345).epsilon(1e-6));
        REQUIRE(verification(2, 0) != Approx(10.234523).epsilon(1e-6));
    }

    SECTION("Check that a matrix with zero diagonal throws an exception")
    {
        NumLA::Matrix<double, 2, 2> A = {{{0.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {15.0},
            {10.0}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        REQUIRE_THROWS_AS(NumLA::jacobi_iteration(A, b, x0, 100, 1e-6), std::runtime_error);
    }
}

TEST_CASE("Gauss Seidel Solver: solves Ax = b iteratively", "[algorithms][gauss_seidel][iterative][solver][unit][integration]")
{
    SECTION("Solve a simple 2x2 system")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {-9.0},
            {16.0}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        auto x = NumLA::gauss_seidel_solve(A, b, x0, 100, 1e-6);

        // The expected solution is approximately:
        // x ≈ [-1.0, 5.0]
        REQUIRE(x(0, 0) == Approx(-1.0).epsilon(1e-6));
        REQUIRE(x(1, 0) == Approx(5.0).epsilon(1e-6));
    }

    SECTION("Solve a 2x2 system with high precision requirements")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {15.57823423424789},
            {-78.8934789778678952343}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        auto x = NumLA::gauss_seidel_solve(A, b, x0, 100, 1e-20);

        auto verification = A * x;

        REQUIRE(verification(0, 0) == Approx(15.57823423424789).epsilon(1e-20));
        REQUIRE(verification(1, 0) == Approx(-78.8934789778678952343).epsilon(1e-20));
    }

    SECTION("Solve with default parameters for max_iterations and tolerance")
    {
        NumLA::Matrix<double, 2, 2> A = {{{4.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {15.57823423424789},
            {-78.8934789778678952343}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        auto x = NumLA::gauss_seidel_solve(A, b, x0);

        auto verification = A * x;

        REQUIRE(verification(0, 0) == Approx(15.57823423424789).epsilon(1e-12));
        REQUIRE(verification(1, 0) == Approx(-78.8934789778678952343).epsilon(1e-12));
    }

    SECTION("Check that solver do not converge with small max_iteration")
    {
        NumLA::Matrix<double, 3, 3> A = {{{4.0, -1.0, 0.0},
                                          {-1.0, 4.0, -1.0},
                                          {0.0, -1.0, 3.0}}};

        NumLA::ColVector<double, 3> b = {
            {15.234523},
            {10.2345},
            {10.234523}
        };    

        NumLA::ColVector<double, 3> x0 = {
            {0.0},
            {0.0},
            {0.0}
        };

        auto x = NumLA::gauss_seidel_solve(A, b, x0, 5, 1e-6);

        auto verification = A * x;

        // std::cout << "Verification (A * x):\n" << verification << "\n";

        REQUIRE(verification(0, 0) != Approx(15.234523).epsilon(1e-6));
        REQUIRE(verification(1, 0) != Approx(10.2345).epsilon(1e-6));
        // REQUIRE(verification(2, 0) != Approx(10.234523).epsilon(1e-6));
    }

    SECTION("Check that a matrix with zero diagonal throws an exception")
    {
        NumLA::Matrix<double, 2, 2> A = {{{0.0, -1.0},
                                          {-1.0, 3.0}}};

        NumLA::ColVector<double, 2> b = {
            {15.0},
            {10.0}};

        NumLA::ColVector<double, 2> x0 = {
            {0.0},
            {0.0}};

        REQUIRE_THROWS_AS(NumLA::gauss_seidel_solve(A, b, x0, 100, 1e-6), std::runtime_error);
    }
}
