// Identical minimal compile shim for the pinned upstream TSVC s319 inner loop.
using real_t = float;
real_t *a, *b, *c, *d, *e;
real_t tsvc_observed_scalar;
#define LEN_1D 32000
real_t s319() {
    real_t sum;
    sum = 0.;
for (int i = 0; i < LEN_1D; i++) {
            a[i] = c[i] + d[i];
            sum += a[i];
            b[i] = c[i] + e[i];
            sum += b[i];
        }
    tsvc_observed_scalar = sum;
    return sum;
}

#undef min

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>

static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
static real_t input_value(int slot, int index) {
  return static_cast<real_t>(((index * 37 + slot * 61 + 19) % 257 - 128)) / 7.0f;
}
static std::string run_case(bool special, bool misaligned, const std::string& name) {
  const int logical = LEN_1D;
  std::vector<std::vector<real_t>> storage(5);
  for (int slot = 0; slot < 5; ++slot) {
    storage[slot].resize(static_cast<size_t>(logical) + 2, 0.0f);
    real_t* data = storage[slot].data() + (misaligned ? 1 : 0);
    for (int index = 0; index < logical; ++index) data[index] = input_value(slot, index);
    if (special) {
      data[0] = std::numeric_limits<real_t>::quiet_NaN();
      data[1] = std::numeric_limits<real_t>::infinity();
      data[2] = -0.0f;
    }
  }
  // The five upstream arrays are separate allocations in this valid-input contract.
  a = storage[0].data() + (misaligned ? 1 : 0);
  b = storage[1].data() + (misaligned ? 1 : 0);
  c = storage[2].data() + (misaligned ? 1 : 0);
  d = storage[3].data() + (misaligned ? 1 : 0);
  e = storage[4].data() + (misaligned ? 1 : 0);
  const real_t returned = s319();
  uint64_t hash = UINT64_C(1469598103934665603);
  real_t* arrays[] = {a, b, c, d, e};
  for (real_t* array : arrays) for (int index = 0; index < logical; ++index) {
    uint32_t bits; std::memcpy(&bits, &array[index], sizeof(bits)); hash = mix(hash, bits);
  }
  for (real_t value : {returned, tsvc_observed_scalar}) {
    uint32_t bits; std::memcpy(&bits, &value, sizeof(bits)); hash = mix(hash, bits);
  }
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash;
  return output.str();
}
int main() {
  std::cout << run_case(false, false, "ordinary") << "\n";
  std::cout << run_case(true, false, "special_nan_inf_signed_zero") << "\n";
  std::cout << run_case(false, true, "misaligned") << "\n";
  return 0;
}
