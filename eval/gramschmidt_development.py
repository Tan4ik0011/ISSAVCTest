"""Own development fixture. Never count this as held-out coverage."""
FLAT=r'''#include <math.h>
#include <polybench.h>
#include "gramschmidt.h"
void own_flat(int rows,int columns,int pitch,DATA_TYPE *values,DATA_TYPE *factor,DATA_TYPE *unit) {
  const int stop=rows, finish=columns;
  for(int pivot=0;pivot<finish;++pivot) {
    DATA_TYPE square=0;
    for(int x=0;x<stop;++x) square+=values[x*pitch+pivot]*values[x*pitch+pivot];
    factor[pivot*pitch+pivot]=SQRT_FUN(square);
    for(int x=0;x<stop;++x) unit[x*pitch+pivot]=values[x*pitch+pivot]/factor[pivot*pitch+pivot];
    for(int y=pivot+1;y<finish;++y) {
      DATA_TYPE dot=0;
      for(int x=0;x<stop;++x) dot+=values[y+pitch*x]*unit[x*pitch+pivot];
      factor[pivot*pitch+y]=dot;
      for(int x=0;x<stop;++x) values[x*pitch+y]-=factor[pivot*pitch+y]*unit[x*pitch+pivot];
    }
  }
}
'''

if __name__=='__main__':
    import json
    from Backend.checked_gramschmidt import ROOT
    from Backend.benchmarker import BenchmarkEngine
    from Backend.gramschmidt_runner import run_gramschmidt_job
    protocol=json.loads((ROOT/'eval/gramschmidt_protocol.json').read_text())
    protocol['verification']['padding']=[0];protocol['benchmarks']=[]
    print(json.dumps(run_gramschmidt_job(BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002,performance_samples=31),FLAT,protocol)))
