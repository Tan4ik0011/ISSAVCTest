void kernel(int m, int* nnzInRow, int* cols, int* vals, int* tmpNNZ, int* tmpCols, int* tmpVals) {
for(int rownum=0; rownum<m; rownum++)
  {
    tmpNNZ[rownum] = nnzInRow[rownum];
    tmpCols[rownum] = cols[rownum];
    tmpVals[rownum] = vals[rownum];
  }
}
