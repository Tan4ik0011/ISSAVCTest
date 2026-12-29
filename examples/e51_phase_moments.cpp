#include <array>

double phase_moments(const std::array<double,33>& x,
                     const std::array<double,33>& y, int n) {
    double sx = 0, sy = 0, sxy = 0, sx2y = 0, sx2 = 0, sx3 = 0, sx4 = 0;
    for (int i = 0; i < n; ++i) {
        sx += x[i];
        sy += y[i];
        sxy += x[i] * y[i];
        sx2y += x[i] * x[i] * y[i];
        sx2 += x[i] * x[i];
        sx3 += x[i] * x[i] * x[i];
        sx4 += x[i] * x[i] * x[i] * x[i];
    }
    return sx + sy + sxy + sx2y + sx2 + sx3 + sx4;
}
