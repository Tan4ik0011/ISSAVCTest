void kernel(int array_size, float* a, float* b, float* c, float initA, float initB, float initC) {
for (int i = 0; i < array_size; i++) {
    a[i] = initA;
    b[i] = initB;
    c[i] = initC;
  }
}
