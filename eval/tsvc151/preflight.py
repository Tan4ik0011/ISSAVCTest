"""Baseline-only native checks. Does not contact Qwen or optimize code."""
import argparse
import json
from pathlib import Path
from Backend.benchmarker import BenchmarkEngine, CompilerConfig
from Backend.generated_runner import FLAGS
from Backend.generated_tsvc import run_tsvc_job
from Backend.tsvc_context import catalog, contract

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--cases',nargs='*');args=parser.parse_args()
    root=Path(__file__).resolve().parents[2];out=root/'work/tsvc151-20261011/preflight';out.mkdir(parents=True,exist_ok=True)
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    engine.configs=(CompilerConfig('GCC -O3','g++',FLAGS),CompilerConfig('Clang -O3','clang++',FLAGS))
    engine.sanitizer_flags=tuple((name,tuple(flags)+('-mavx2','-ffp-contract=off')) for name,flags in engine.sanitizer_flags)
    for case in catalog()['cases']:
        if args.cases and case['id'] not in args.cases:continue
        source=(root/case['source']).read_text(encoding='utf-8')
        result=run_tsvc_job(engine,source,source,contract(source),measure_performance=False)
        (out/(case['id']+'.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps({'case':case['id'],'passed':result['validation_passed'],'stage':result.get('failure_stage'),
            'error':(result.get('error') or '')[:650],'configurations':len(result['sanitizers'])+len(result['results'])}),flush=True)

if __name__=='__main__':main()
