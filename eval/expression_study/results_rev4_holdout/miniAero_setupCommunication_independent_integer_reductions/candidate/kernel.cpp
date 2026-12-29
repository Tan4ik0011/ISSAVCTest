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
