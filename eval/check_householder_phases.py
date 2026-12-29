import argparse
import json
import os
from Backend.benchmarker import BenchmarkEngine
from Backend.householder_phases import run_householder_phases


def main():
    parser=argparse.ArgumentParser(description='Full double/float Hessenberg procedure, SIMD left update, independent phase profiles')
    parser.add_argument('--type',choices=('double','float'),default='double')
    parser.add_argument('--samples',type=int,default=15)
    args=parser.parse_args()
    if hasattr(os,'sched_getaffinity'): os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
    engine=BenchmarkEngine(sandbox_uid=int(os.environ.get('BENCHMARK_SANDBOX_UID','10002')),sandbox_gid=int(os.environ.get('BENCHMARK_SANDBOX_GID','10002')))
    print(json.dumps(run_householder_phases(engine,args.type,args.samples),ensure_ascii=True,indent=2,allow_nan=False))


if __name__=='__main__': main()
