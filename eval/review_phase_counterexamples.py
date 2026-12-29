"""Read-only review: reproduce failures without changing generators."""
import json
import os
import tempfile
from pathlib import Path
from Backend.benchmarker import BenchmarkEngine
from Backend.numeric_process import bounded_run
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import prepare_phase,generate_phase_candidate

CASES={
'unary_negative_zero':r'''#include <stdio.h>
#include <stdint.h>
#include <string.h>
void f(double*x,double*y,int n){for(int i=0;i<n;i++)y[i]=-x[i];}
int main(void){double x[16]={0},y[16]={0};f(x,y,16);for(int i=0;i<16;i++){uint64_t u;memcpy(&u,y+i,8);printf("%016llx ",(unsigned long long)u);}puts("");return 0;}
''',
'repeated_accumulator':r'''#include <stdio.h>
float f(float*x,float*y,int n){float s=0;for(int i=0;i<n;i++){s+=x[i];s+=y[i];}return s;}
int main(void){float x[32],y[32];for(int i=0;i<32;i++){x[i]=1e20f;y[i]=-1e20f;}printf("%.9g\n",f(x,y,32));return 0;}
''',
'unsigned_index_wrap':r'''#include <stdio.h>
#include <limits.h>
void f(double*a,double*b,int n,unsigned off){for(unsigned i=1;i<=n;i++)a[i+off]+=b[i+off];}
int main(void){double a[8]={0},b[8]={1,2,3,4,5,6,7,8};f(a,b,8,UINT_MAX);for(int i=0;i<8;i++)printf("%.0f ",a[i]);puts("");return 0;}
''',
'masked_first_address':r'''#include <stdio.h>
double f(void){double x[7]={1,2,3,4,5,6,7},s=0;for(int i=0;i<8;i++)if(i!=0)s+=x[i-1];return s;}
int main(void){printf("%.0f\n",f());return 0;}
''',
}


def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    output=Path('/results');output.mkdir(exist_ok=True)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    records=[]
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp);os.chown(root,10002,10002)
        for name,source in CASES.items():
            path=root/'original.c';path.write_text(source)
            patterns=discover_kernel_patterns(path,CompilationContext(('-x','c','-std=c99'),str(root)))['patterns']
            plans=[prepare_phase(p,source) for p in patterns]
            record={'case':name,'patterns':len(patterns),'checks':[]}
            artifact=output/name;artifact.mkdir(exist_ok=True);(artifact/'original.c').write_text(source)
            bodies={'original':source}
            for v in ('N1','N4','MVV'):
                if any(v in p['variants'] for p in plans):bodies[v]=generate_phase_candidate(source,plans,v).decode()
            for label,body in bodies.items():
                (artifact/(label+'.c')).write_text(body)
                for compiler in ('gcc','clang++'):
                    src=root/(label+'.c');src.write_text(body);exe=root/(label+'-'+compiler)
                    command=[compiler,'-x','c','-std=c99','-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-pie','-no-pie',str(src),'-lm','-o',str(exe)]
                    built=bounded_run(engine,command,cwd=root,timeout=60,memory_limit=None)
                    if built.returncode:record['checks'].append({'label':label,'compiler':compiler,'build_failed':built.stderr});continue
                    run=bounded_run(engine,[str(exe)],cwd=root,timeout=10,memory_limit=None)
                    record['checks'].append({'label':label,'compiler':compiler,'returncode':run.returncode,'stdout':run.stdout,'stderr':run.stderr[-2500:]})
            records.append(record);print(json.dumps(record),flush=True)
    (output/'report.json').write_text(json.dumps(records,indent=2))


if __name__=='__main__':main()
