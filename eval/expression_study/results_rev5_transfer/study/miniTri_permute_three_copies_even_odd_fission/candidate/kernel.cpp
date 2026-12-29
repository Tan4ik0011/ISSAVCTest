void kernel(int m, int* nnzInRow, int* cols, int* vals, int* tmpNNZ, int* tmpCols, int* tmpVals) {
for(int rownum=0; rownum<m; rownum++)
  tmpNNZ[rownum] = nnzInRow[rownum];
  tmpVals[rownum] = vals[rownum];
}
for(int rownum=0; rownum<m; rownum++)
  tmpCols[rownum] = cols[rownum];
}
}
