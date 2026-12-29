#include <array>
#include <cstdio>
#include <cstring>
#include <limits>

float *a, *b, *c, *d, *e;
float tsvc_observed_scalar;
float s272(int, void*);
float candidate(int, void*);

using Buffer = std::array<float, 264>;
using Buffers = std::array<Buffer, 5>;
using Kernel = float (*)(int, void*);

struct Outputs {
    float returned;
    float observed;
};

Outputs invoke(Kernel kernel, Buffers& data, int n, int threshold) {
    // Vary alignment across arrays and leave guards on both sides.
    a = data[0].data() + 1;
    b = data[1].data() + 2;
    c = data[2].data() + 3;
    d = data[3].data() + 4;
    e = data[4].data() + 5;
    tsvc_observed_scalar = -99.0f;
    float returned = kernel(n, &threshold);
    return {returned, tsvc_observed_scalar};
}

bool same_bits(float left, float right) {
    return std::memcmp(&left, &right, sizeof(float)) == 0;
}

int main() {
    constexpr int threshold = 2;
    int count = 0;
    for (int n : {0, 1, 3, 7, 8, 15, 16, 17, 31, 32, 33, 64, 129, 257}) {
        for (int mask = 0; mask < 4; ++mask) {
            Buffers ref{};
            for (int i = 0; i < static_cast<int>(ref[0].size()); ++i) {
                for (int k = 0; k < 4; ++k)
                    ref[k][i] = ((i * 19 + k * 11) % 61 - 30) / (3.1f + k);
                const float mixed[] = {-4, threshold, 7,
                                       std::numeric_limits<float>::quiet_NaN()};
                switch (mask) {
                    case 0: ref[4][i] = -1; break;
                    case 1: ref[4][i] = threshold; break;
                    case 2: ref[4][i] = mixed[i % 4]; break;
                    default: ref[4][i] = (i % 17 == 0) ? 9 : -2;
                }
            }
            Buffers edited = ref;
            const Outputs expected = invoke(s272, ref, n, threshold);
            const Outputs actual = invoke(candidate, edited, n, threshold);
            bool ok = same_bits(expected.returned, actual.returned) &&
                      same_bits(expected.observed, actual.observed);
            for (int k = 0; k < 5; ++k)
                ok = ok && std::memcmp(ref[k].data(), edited[k].data(),
                                       ref[k].size() * sizeof(float)) == 0;
            if (!ok) {
                std::fprintf(stderr, "Mismatch for n=%d mask=%d\n", n, mask);
                return 1;
            }
            ++count;
        }
    }
    std::printf("%d cases passed\n", count);
}
