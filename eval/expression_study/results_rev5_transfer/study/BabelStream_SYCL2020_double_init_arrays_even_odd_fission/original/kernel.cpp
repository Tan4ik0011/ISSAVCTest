#include <cstddef>
using std::size_t;
void kernel(std::size_t array_size, double* a, double* b, double* c, double initA, double initB, double initC) {
for (size_t i = 0; i < array_size; i++) {
    a[i] = initA;
    b[i] = initB;
    c[i] = initC;
  }
}
