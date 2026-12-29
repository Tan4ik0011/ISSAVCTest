void kernel(int nswap, int* pbc_any, int* pbc_flagx, int* pbc_flagy, int* pbc_flagz, int* pbc_flags) {
for(int iswap = 0; iswap < nswap; iswap++)
  pbc_flags[iswap * 4 + 0] = pbc_any[iswap];
  pbc_flags[iswap * 4 + 2] = pbc_flagy[iswap];
}
for(int iswap = 0; iswap < nswap; iswap++)
  pbc_flags[iswap * 4 + 1] = pbc_flagx[iswap];
  pbc_flags[iswap * 4 + 3] = pbc_flagz[iswap];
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

void kernel(int, int*, int*, int*, int*, int*);
static std::string run_case(int n, bool alias_flags_any, const std::string& name) {
  const std::size_t allocated = static_cast<std::size_t>(4 * n + 4);
  std::vector<int> any(allocated), flagx(allocated), flagy(allocated);
  std::vector<int> flagz(allocated), flags(allocated);
  std::vector<int*> slots{any.data(), flagx.data(), flagy.data(), flagz.data(), flags.data()};
  for (int slot = 0; slot < 5; ++slot)
    for (std::size_t index = 0; index < allocated; ++index)
      slots[slot][index] = input_value(slot, static_cast<int>(index));
  if (n == 2) {
    any[1] = 11;
    flagx[0] = 99;
  }
  int* flags_pointer = alias_flags_any ? any.data() : flags.data();
  kernel(n, any.data(), flagx.data(), flagy.data(), flagz.data(), flags_pointer);
  uint64_t hash = UINT64_C(1469598103934665603);
  hash_cells(hash, any.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flagx.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flagy.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flagz.data(), static_cast<std::size_t>(n));
  hash_cells(hash, flags_pointer, static_cast<std::size_t>(4 * n));
  const int observable = n > 1 ? flags_pointer[4] : -1;
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash
         << ";obs=" << std::dec << observable;
  return output.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, false, "size_" + std::to_string(n)) << "\n";
  std::cout << run_case(2, true, "alias_flags_any_2") << "\n";
  return 0;
}
