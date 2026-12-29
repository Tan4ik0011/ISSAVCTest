#ifndef UTILS_HPP
#define UTILS_HPP

#include <iostream>
#include <vector>
#include <cmath>
#include <iomanip>
#include <functional>
#include <stdexcept>
#include <string>

namespace nm {

// ─── Pretty Print Helpers ──────────────────────────────────────────────────

inline void print_header(const std::string& title) {
    std::cout << "\n╔══════════════════════════════════════════════════════════════╗\n";
    std::cout << "║  " << std::left << std::setw(56) << title << "║\n";
    std::cout << "╚══════════════════════════════════════════════════════════════╝\n\n";
}

inline void print_section(const std::string& section) {
    std::cout << "─── " << section << " ───\n";
}

inline void print_result(const std::string& label, double value) {
    std::cout << std::left << std::setw(30) << label << ": " << value << "\n";
}

inline void print_separator() {
    std::cout << std::string(62, '-') << "\n";
}

// ─── Vector / Matrix Utilities ─────────────────────────────────────────────

inline void print_vector(const std::string& label, const std::vector<double>& v) {
    std::cout << label << ": [";
    for (size_t i = 0; i < v.size(); ++i) {
        std::cout << std::fixed << std::setprecision(6) << v[i];
        if (i < v.size() - 1) std::cout << ", ";
    }
    std::cout << "]\n";
}

inline void print_matrix(const std::string& label, const std::vector<std::vector<double>>& A) {
    std::cout << label << ":\n";
    int n = A.size();
    for (int i = 0; i < n; ++i) {
        std::cout << "  [";
        for (int j = 0; j < n; ++j) {
            std::cout << std::fixed << std::setprecision(6) << std::setw(12) << A[i][j];
        }
        std::cout << " ]\n";
    }
}

inline std::vector<double> mat_vec_mul(const std::vector<std::vector<double>>& A,
                                        const std::vector<double>& x) {
    int n = A.size();
    std::vector<double> b(n, 0.0);
    for (int i = 0; i < n; ++i)
        for (int j = 0; j < n; ++j)
            b[i] += A[i][j] * x[j];
    return b;
}

inline double vec_norm(const std::vector<double>& v) {
    double sum = 0.0;
    for (auto& x : v) sum += x * x;
    return std::sqrt(sum);
}

inline double vec_max_diff(const std::vector<double>& a, const std::vector<double>& b) {
    double mx = 0.0;
    for (size_t i = 0; i < a.size(); ++i)
        mx = std::max(mx, std::fabs(a[i] - b[i]));
    return mx;
}

// ─── Mathematical Constants & Functions ─────────────────────────────────────

inline double factorial(int n) {
    double result = 1.0;
    for (int i = 2; i <= n; ++i) result *= i;
    return result;
}

inline double comb(int n, int k) {
    return factorial(n) / (factorial(k) * factorial(n - k));
}

// ─── Prompt Helpers ───────────────────────────────────────────────────────

inline double prompt_double(const std::string& prompt) {
    double val;
    std::cout << prompt;
    std::cin >> val;
    return val;
}

inline int prompt_int(const std::string& prompt) {
    int val;
    std::cout << prompt;
    std::cin >> val;
    return val;
}

} // namespace nm

#endif // UTILS_HPP
