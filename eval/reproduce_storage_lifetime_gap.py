"""Owned structural counterexample, not an internet corpus member.

Run before hardening the rule; historical replay overlays the archived rule.
"""
import json,os,tempfile
from pathlib import Path
from Backend.checked_gramschmidt import GSContext,ROOT
from Backend.checked_projection_region import discover_projection_plan,build_projection_candidate
from Backend.projection_region_runner import bridge
from Backend.benchmarker import BenchmarkEngine
from Backend.gramschmidt_runner import FLAGS

SOURCE='''void project(double *a,const double *v,double *c,int rows,int columns,int pitch,int first){
 for(int j=first;j<columns;++j){
  static double sum=0;
  for(int i=0;i<rows;++i)sum+=a[i*pitch+j]*v[i];
  c[j]=sum;
  for(int i=0;i<rows;++i)a[i*pitch+j]-=v[i]*sum;
 }
}
'''
HARNESS='''#include <iostream>
extern "C" void pr_original(int,int,int,int,int,double**);
extern "C" void pr_candidate(int,int,int,int,int,double**);
int main(){double a[4]={1,2,3,4},b[4]={1,2,3,4},v[4]={1},w[4]={1},c[4]={},d[4]={},aux[4]={},other[4]={};double*x[]={a,v,c,aux},*y[]={b,w,d,other};pr_original(1,4,4,0,0,x);pr_candidate(1,4,4,0,0,y);std::cout<<"{\\\"original_second_coefficient\\\":"<<c[1]<<",\\\"candidate_second_coefficient\\\":"<<d[1]<<",\\\"mismatch\\\":"<<(c[1]!=d[1]?"true":"false")<<"}";return c[1]!=d[1]?0:2;}
'''
def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    ctx=GSContext('double',32,33,0);plan=discover_projection_plan(SOURCE,ctx);candidate=build_projection_candidate(SOURCE,plan,ctx)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    with tempfile.TemporaryDirectory(prefix='isac-storage-gap-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        def run(command):
            r=engine._run_process(command,cwd=cwd,timeout=30,memory_limit=1024*1024*1024,cpu_limit=30)
            if r.returncode:raise RuntimeError(r.stderr)
            return r.stdout
        (cwd/'original.c').write_text(SOURCE);(cwd/'candidate.c').write_text(candidate);(cwd/'harness.cpp').write_text(HARNESS)
        for kind in ('original','candidate'):
            path=cwd/(kind+'wrapper.c');text,_,_=bridge(SOURCE,ctx,kind);path.write_text(text)
            run(['gcc',*FLAGS,*ctx.flags(),'-c',str(path),'-o',str(cwd/(kind+'.o'))])
        run(['g++','-O3','-mavx2','-ffp-contract=off',str(cwd/'harness.cpp'),str(cwd/'original.o'),str(cwd/'candidate.o'),'-o',str(cwd/'verify')])
        print(run([str(cwd/'verify')]))
if __name__=='__main__':main()
