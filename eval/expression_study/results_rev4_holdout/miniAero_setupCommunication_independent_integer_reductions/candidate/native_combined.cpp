// Minimal compile shim; the selected upstream loop remains byte-exact.
int num_procs_;
int *recvCount, *sendCount;
void kernel(int* observed) {
  int total_recvCount=0;
  int total_sendCount=0;
for(int i=0; i<num_procs_; ++i){
  total_recvCount += recvCount[i];
}
for(int i=0; i<num_procs_; ++i){
  total_sendCount += sendCount[i];
}
  observed[0] = total_recvCount;
  observed[1] = total_sendCount;
}

#undef min

#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
void kernel(int*);
static uint64_t mix(uint64_t left, uint64_t right) {
  return (left ^ right) * UINT64_C(1099511628211);
}
static std::string run_case(int n, bool alias, const std::string& name) {
  std::vector<int> recv_storage(static_cast<size_t>(n));
  std::vector<int> send_storage(static_cast<size_t>(n));
  for (int slot = 0; slot < 2; ++slot) {
    auto& storage = slot == 0 ? recv_storage : send_storage;
    for (int index = 0; index < n; ++index)
      storage[static_cast<size_t>(index)] = (index * 37 + slot * 61 + 19) % 65;
  }
  recvCount = recv_storage.data();
  sendCount = alias ? recv_storage.data() : send_storage.data();
  num_procs_ = n;
  int observed[2] = {-1, -1};
  kernel(observed);
  uint64_t hash = UINT64_C(1469598103934665603);
  for (int slot = 0; slot < 2; ++slot) {
    const auto& storage = slot == 0 ? recv_storage : send_storage;
    for (int value : storage) hash = mix(hash, static_cast<uint32_t>(value));
  }
  for (int value : observed) hash = mix(hash, static_cast<uint32_t>(value));
  std::ostringstream output;
  output << name << " " << observed[0] << "," << observed[1] << ";"
         << std::hex << std::setw(16) << std::setfill('0') << hash;
  return output.str();
}
int main() {
  for (int n : {0, 1, 2, 3, 7, 8, 31, 32, 33, 1024})
    std::cout << run_case(n, false, "size_" + std::to_string(n)) << "\n";
  for (int n : {8, 33})
    std::cout << run_case(n, true, "adapter_alias_" + std::to_string(n)) << "\n";
  return 0;
}
