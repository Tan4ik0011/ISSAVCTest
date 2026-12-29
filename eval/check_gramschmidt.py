"""End-to-end original PolyBench route; run only inside benchmark-runner."""
import argparse
import difflib
import json
from pathlib import Path
from Backend.benchmarker import BenchmarkEngine
from Backend.checked_gramschmidt import POLY,ROOT
from Backend.gramschmidt_runner import run_gramschmidt_job

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source',default=str(POLY/'linear-algebra/solvers/gramschmidt/gramschmidt.c'))
    args=parser.parse_args();source=Path(args.source).read_text()
    protocol=json.loads((ROOT/'eval/gramschmidt_protocol.json').read_text())
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002,performance_samples=31)
    result=run_gramschmidt_job(engine,source,protocol)
    result['source_path']=args.source
    from Backend.checked_gramschmidt import sha
    result['raw_source_sha256']=sha(Path(args.source).read_bytes())
    result['protocol_sha256']=sha((ROOT/'eval/gramschmidt_protocol.json').read_bytes())
    result['diffs']={key:''.join(difflib.unified_diff(source.splitlines(True),candidate['code'].splitlines(True),fromfile='gramschmidt.c',tofile='gramschmidt.columns.c')) for key,candidate in result['candidates'].items()}
    result['outputs']=[]
    for selection in result['selection']:
        key=json.dumps(selection['context'],sort_keys=True)
        code=result['candidates'][key]['code'] if selection['selected_variant']=='columns_avx2' else source
        result['outputs'].append({**selection,'selected_code':code,'selected_sha256':sha(code.encode())})
    print(json.dumps(result,ensure_ascii=True,indent=2))

if __name__=='__main__':main()
