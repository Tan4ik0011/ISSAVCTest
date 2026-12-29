#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace Simd { namespace Base {
void AbsDifferenceSum(const uint8_t*, size_t, const uint8_t*, size_t,
                      size_t, size_t, uint64_t*);
}}

int main() {
    unsigned cases = 0;
    for (size_t w : {0, 1, 7, 8, 15, 16, 31, 32, 63, 64, 65, 257}) {
        for (size_t h : {0, 1, 3, 13}) {
            for (unsigned seed = 1; seed <= 5; ++seed) {
                const size_t sa = w + 7, sb = w + 3;
                std::vector<uint8_t> a(sa*(h+1)), b(sb*(h+1));
                uint32_t s = seed;
                for (auto* p : {&a, &b}) {
                    for (auto& v : *p) {
                        s = 1664525u*s + 1013904223u;
                        v = static_cast<uint8_t>(s >> 24);
                    }
                }
                uint64_t expected = 0, actual = UINT64_MAX;
                for (size_t y=0; y<h; ++y)
                    for (size_t x=0; x<w; ++x)
                        expected += std::abs(int(a[y*sa+x]) - int(b[y*sb+x]));
                Simd::Base::AbsDifferenceSum(a.data(),sa,b.data(),sb,w,h,&actual);
                if (actual != expected) return 1;
                ++cases;
            }
        }
    }
    std::printf("%u cases passed\n", cases);
}
