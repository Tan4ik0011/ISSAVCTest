"""Reproduce the row portfolio study, explicitly including work beyond LLC."""
from pathlib import Path
from dataclasses import asdict
import argparse,json,time
from Backend.benchmarker import BenchmarkEngine
from Backend.checked_leading_vectors import discover_leading_vectors_plans,build_leading_vectors_candidate
from Backend.leading_vectors_runner import run_leading_vectors_job

CASES={
    'rows_f64':('e41_leading_vectors.cpp',None,'double'),
    'rows_f32':('e41_leading_vectors.cpp',None,'float'),
    'strided_submatrix':('e46_strided_submatrix.cpp',dict(matrix_offset=3,vector_offset=2,vector_step=2),'double'),
    'column_major':('e47_column_major_rows.cpp',None,'double'),
    'pointer_rows':('e48_pointer_rows.cpp',None,'double'),
}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--case',choices=CASES,action='append')
    parser.add_argument('--resume-from',help='Reuse exact verified native candidates; remeasure and verify the generated dispatcher')
    args=parser.parse_args();output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    root=Path(__file__).resolve().parents[1]
    for name in args.case or CASES:
        filename,bindings,precision=CASES[name];source=(root/'examples'/filename).read_text(encoding='utf-8')
        if precision=='float':source=source.replace('double','float').replace('0.0;','0.0f;')
        plan,=discover_leading_vectors_plans(source);begin=time.monotonic()
        print(json.dumps({'case':name,'stage':'verification_and_measurement'}),flush=True)
        engine=BenchmarkEngine(performance_samples=31,sandbox_uid=10002,sandbox_gid=10002)
        try:
            if args.resume_from:
                from Backend.row_portfolio_runner import run_row_portfolio
                cached=json.loads((Path(args.resume_from)/(name+'.json')).read_text(encoding='utf-8'))
                result=run_row_portfolio(engine,source,plan,bindings,cached_result=cached)
            else:result=run_leading_vectors_job(engine,source,build_leading_vectors_candidate(source,plan),asdict(plan),scalar_bindings=bindings)
        except Exception as exc:
            result={'success':False,'error':str(exc),'error_type':type(exc).__name__}
        result.update(study_case=name,source_kind='own_control_example',elapsed_seconds=time.monotonic()-begin)
        (output/(name+'.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps({'case':name,'success':result['success'],'choices':result.get('selection',{}).get('geometry_choices'),'error':result.get('error')}),flush=True)

if __name__=='__main__':main()
