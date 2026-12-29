void kernel(int m, int* nnzInRow, int* cols, int* vals, int* tmpNNZ, int* tmpCols, int* tmpVals) {
for(int rownum=0; rownum<m; rownum++)
  tmpNNZ[rownum] = nnzInRow[rownum];
  tmpVals[rownum] = vals[rownum];
}
for(int rownum=0; rownum<m; rownum++)
  tmpCols[rownum] = cols[rownum];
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

void kernel(int, int*, int*, int*, int*, int*, int*);
static std::string run_case(int n, int alias_mode, const std::string& name) {
  const std::size_t allocated = static_cast<std::size_t>(n + 4);
  std::vector<int> nnz(allocated), cols(allocated), vals(allocated);
  std::vector<int> tmp_nnz(allocated), tmp_cols(allocated), tmp_vals(allocated);
  std::vector<int> overlap(static_cast<std::size_t>(2 * n + 4));
  std::vector<int*> slots{nnz.data(), cols.data(), vals.data(),
                          tmp_nnz.data(), tmp_cols.data(), tmp_vals.data(), overlap.data()};
  for (int slot = 0; slot < 7; ++slot)
    for (std::size_t index = 0; index < (slot == 6 ? overlap.size() : allocated); ++index)
      slots[slot][index] = input_value(slot, static_cast<int>(index));
  int* nnz_pointer = nnz.data();
  int* cols_pointer = cols.data();
  int* vals_pointer = vals.data();
  int* tmp_nnz_pointer = tmp_nnz.data();
  int* tmp_cols_pointer = tmp_cols.data();
  int* tmp_vals_pointer = tmp_vals.data();
  if (alias_mode == 1) tmp_nnz_pointer = nnz_pointer;
  if (alias_mode == 2) tmp_cols_pointer = cols_pointer;
  if (alias_mode == 3) tmp_vals_pointer = vals_pointer;
  if (alias_mode == 4) tmp_nnz_pointer = tmp_cols_pointer;
  if (alias_mode == 5) tmp_nnz_pointer = cols_pointer;
  if (alias_mode == 6) tmp_cols_pointer = nnz_pointer;
  if (alias_mode == 7) {
    tmp_nnz_pointer = overlap.data();
    cols_pointer = overlap.data() + 1;
    if (n == 2) {
      overlap[1] = 11;
      nnz[1] = 77;
    }
  }
  kernel(n, nnz_pointer, cols_pointer, vals_pointer,
         tmp_nnz_pointer, tmp_cols_pointer, tmp_vals_pointer);
  uint64_t hash = UINT64_C(1469598103934665603);
  hash_cells(hash, nnz_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, cols_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, vals_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, tmp_nnz_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, tmp_cols_pointer, static_cast<std::size_t>(n));
  hash_cells(hash, tmp_vals_pointer, static_cast<std::size_t>(n));
  const int observable = n > 0 ? tmp_cols_pointer[0] : -1;
  std::ostringstream output;
  output << name << " " << std::hex << std::setw(16) << std::setfill('0') << hash
         << ";obs=" << std::dec << observable;
  return output.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, 0, "size_" + std::to_string(n)) << "\n";
  for (int mode = 1; mode <= 6; ++mode)
    for (int n : {2, 8, 33})
      std::cout << run_case(n, mode, "alias_" + std::to_string(mode) + "_" + std::to_string(n)) << "\n";
  std::cout << run_case(2, 7, "shifted_tmpNNZ1_cols0_2") << "\n";
  return 0;
}
