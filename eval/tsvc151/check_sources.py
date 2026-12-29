import json
from pathlib import Path
from Backend.candidate_patch import validate_candidate, harness_contract
from Backend.tsvc_context import catalog

def main():
    root=Path(__file__).resolve().parents[2]
    failures=[]
    for case in catalog()['cases']:
        source=(root/case['source']).read_text(encoding='utf-8')
        try:
            diagnostics=validate_candidate(source,source)
            assert harness_contract(source)['case_id']==case['id']
            if diagnostics:failures.append({'case':case['id'],'diagnostics':diagnostics})
        except Exception as exc:failures.append({'case':case['id'],'error':str(exc)})
    output=root/'work/tsvc151-20261011/source-checks.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps({'checked':151,'failures':failures},indent=2),encoding='utf-8')
    print(json.dumps({'checked':151,'failure_count':len(failures),'failures':failures[:8]}),flush=True)
    return bool(failures)

if __name__=='__main__':raise SystemExit(main())
