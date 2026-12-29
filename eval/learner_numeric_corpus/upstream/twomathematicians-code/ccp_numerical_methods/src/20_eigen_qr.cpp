/**
 * 20_eigen_qr.cpp — QR Algorithm for All Eigenvalues
 *
 * Iteratively decomposes A = QR, then replaces A with RQ.  Under mild
 * conditions this converges to an upper-triangular matrix whose diagonal
 * contains the eigenvalues.
 *
 * Uses modified Gram-Schmidt for QR factorisation (more numerically stable).
 *
 * Build:     g++ -std=c++17 -Iinclude src/20_eigen_qr.cpp -o 20_eigen_qr
 * Run:       ./20_eigen_qr
 */

#include "utils.hpp"
#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>

// Modified Gram-Schmidt: A = Q * R
void qr_decompose(const std::vector<std::vector<double>>& A,
                  std::vector<std::vector<double>>& Q,
                  std::vector<std::vector<double>>& R) {
    int n = A.size();
    std::vector<std::vector<double>> V = A;
    R.assign(n, std::vector<double>(n, 0.0));
    Q.assign(n, std::vector<double>(n, 0.0));

    for (int i = 0; i < n; ++i) {
        for (int j = 0; j < i; ++j) {
            double dot = 0.0;
            for (int k = 0; k < n; ++k) dot += V[j][k] * V[i][k];
            R[j][i] = dot;
            for (int k = 0; k < n; ++k) V[i][k] -= dot * V[j][k];
        }

        double norm = 0.0;
        for (int k = 0; k < n; ++k) norm += V[i][k] * V[i][k];
        norm = std::sqrt(norm);
        R[i][i] = norm;

        for (int k = 0; k < n; ++k)
            Q[k][i] = V[i][k] / norm;
    }
}

// Matrix multiplication: C = A * B
std::vector<std::vector<double>> mat_mul(const std::vector<std::vector<double>>& A,
                                          const std::vector<std::vector<double>>& B) {
    int n = A.size();
    std::vector<std::vector<double>> C(n, std::vector<double>(n, 0.0));
    for (int i = 0; i < n; ++i)
        for (int j = 0; j < n; ++j)
            for (int k = 0; k < n; ++k)
                C[i][j] += A[i][k] * B[k][j];
    return C;
}

int main() {
    nm::print_header("QR Algorithm — All Eigenvalues");

    int n = nm::prompt_int("Enter matrix dimension (n): ");

    std::vector<std::vector<double>> A(n, std::vector<double>(n));
    std::cout << "\nEnter matrix A row by row:\n";
    for (int i = 0; i < n; ++i)
        for (int j = 0; j < n; ++j) {
            std::cout << "  A[" << i << "][" << j << "]: ";
            std::cin >> A[i][j];
        }

    int max_iter = nm::prompt_int("Enter maximum QR iterations: ");
    double tol   = nm::prompt_double("Enter tolerance: ");

    std::vector<std::vector<double>> Q, R;

    std::cout << "\nQR iteration progress:\n";
    std::cout << std::string(72, '-') << "\n";

    for (int iter = 0; iter < max_iter; ++iter) {
        qr_decompose(A, Q, R);
        A = mat_mul(R, Q);  // A_{k+1} = R_k * Q_k

        // Check off-diagonal convergence
        double off = 0.0;
        for (int i = 0; i < n; ++i)
            for (int j = i + 1; j < n; ++j)
                off += A[i][j] * A[i][j];
        off = std::sqrt(off);

        if ((iter + 1) % 10 == 0 || iter == 0 || off < tol) {
            std::cout << "Iter " << std::setw(4) << iter + 1
                      << "  off-diag = " << std::scientific << std::setprecision(6) << off
                      << "  diagonal: [";
            for (int i = 0; i < n; ++i) {
                std::cout << std::fixed << std::setprecision(6) << A[i][i];
                if (i < n - 1) std::cout << ", ";
            }
            std::cout << "]\n";
        }

        if (off < tol) {
            std::cout << std::string(72, '-') << "\n";
            std::cout << "\nConverged after " << iter + 1 << " iterations.\n";
            break;
        }
    }

    std::cout << "\nApproximate eigenvalues (diagonal of converged matrix):\n";
    for (int i = 0; i < n; ++i) {
        std::cout << "  λ" << i << " = " << std::fixed << std::setprecision(10) << A[i][i] << "\n";
    }

    return 0;
}
