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
