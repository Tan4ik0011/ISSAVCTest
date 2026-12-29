#include <cstddef>
using std::size_t;
void kernel(std::size_t array_size, double* a, double* b, double* c, double initA, double initB, double initC) {
for (size_t i = 0; i < array_size; i++)
  a[i] = initA;
  c[i] = initC;
}
for (size_t i = 0; i < array_size; i++)
  b[i] = initB;
}
}

#undef min

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
template <typename T> static uint64_t exact_bits(const T& value) {
  uint64_t bits = 0;
  static_assert(sizeof(T) <= sizeof(bits), "unexpected scalar size");
  std::memcpy(&bits, &value, sizeof(T));
  return bits;
}
template <typename T>
static void hash_cells(uint64_t& hash, const T* values, std::size_t count) {
  for (std::size_t index = 0; index < count; ++index)
    hash = mix(hash, exact_bits(values[index]));
}
static int input_value(int slot, int index) {
  return (index * 37 + slot * 61 + 19) % 257 - 128;
}

using Scalar = double;
void kernel(std::size_t, Scalar*, Scalar*, Scalar*, Scalar, Scalar, Scalar);
static std::string run_case(std::size_t n, bool alias_b_c, const std::string& name) {
  std::vector<Scalar> a(n + 1), b(n + 1), c(n + 1);
  for (std::size_t index = 0; index < n + 1; ++index) {
    a[index] = static_cast<Scalar>(input_value(0, static_cast<int>(index))) / 7;
    b[index] = static_cast<Scalar>(input_value(1, static_cast<int>(index))) / 7;
    c[index] = static_cast<Scalar>(input_value(2, static_cast<int>(index))) / 7;
  }
  Scalar* c_pointer = alias_b_c ? b.data() : c.data();
  kernel(n, a.data(), b.data(), c_pointer,
         static_cast<Scalar>(1.25), static_cast<Scalar>(-2.5), static_cast<Scalar>(3.75));
  uint64_t hash = UINT64_C(1469598103934665603);
  hash_cells(hash, a.data(), n);
  hash_cells(hash, b.data(), n);
  hash_cells(hash, c_pointer, n);
  const uint64_t observed_b = n ? exact_bits(b[0]) : 0;
  const uint64_t observed_c = n ? exact_bits(c_pointer[0]) : 0;
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash
         << ";b=" << observed_b << ";c=" << observed_c;
  return output.str();
}
int main() {
  for (std::size_t n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, false, "size_" + std::to_string(n)) << "\n";
  for (std::size_t n : {1, 8, 33})
    std::cout << run_case(n, true, "alias_b_c_" + std::to_string(n)) << "\n";
  return 0;
}
