"""Prove unchanged v9 dot candidates and observer; do not retry timings."""
import hashlib
import importlib.util
import json
import tempfile
from pathlib import Path
from Backend.egunov_optimizer import NumericExperiment
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_row_batch import build_streaming_verifier

ROOT=Path(__file__).resolve().parents[1]
sha=lambda raw:hashlib.sha256(raw).hexdigest()


def main():
    manifest=json.loads((ROOT/'eval/egunov_numeric_corpus/frozen-50-row-regions-v10.json').read_text())
    record=next(r for r in manifest['records'] if r['id']=='internet-01')
    report_path=ROOT/'work/egunov-phases-v9/internet-01/report.json'
    report=json.loads(report_path.read_text())
    source=ROOT/record['source']['path'];assert sha(source.read_bytes())==report['source_sha256']==record['source']['sha256']
    spec=importlib.util.spec_from_file_location('Backend.frozen_phase_dot_batch_v9',ROOT/'eval/egunov_numeric_corpus/row-regions-v9-rule/Backend/numeric_row_batch.py')
    previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous)
    hashes=[]
    with tempfile.TemporaryDirectory() as tmp:
        exp=NumericExperiment(source,CompilationContext(**record['context']),Path(tmp)/'internet-01',function_usr=record['function_usr'])
        assert exp.cases()==record['cases']==report['cases']
        assert not exp.phase_plans
        for attempt in report['attempts']:
            label=attempt['strategy'];profile=attempt['profile']
            raw=dict(exp.candidate_portfolio(profile))[label]()
            assert sha(raw)==attempt['candidate_sha256']
            assert raw==(report_path.parent/(label+'.cpp')).read_bytes()
            current,cp=build_streaming_verifier(exp,raw,profile,label);combined=cp.read_bytes()
            old,op=previous.build_streaming_verifier(exp,raw,profile,label)
            assert current==old and combined==op.read_bytes()
            hashes.append({'strategy':label,'candidate_sha256':sha(raw),'observer_sha256':sha(current.encode()),'paired_source_sha256':sha(combined)})
    output=ROOT/'work/phase-generators-v1/unchanged-dot-v9-v10.json'
    output.write_text(json.dumps({'id':record['id'],'report_sha256':sha(report_path.read_bytes()),
        'source_scopes_cases_candidates_native_observer_unchanged':True,
        'new_timings_run':False,'measurements_reused_from_v9_without_retry':True,'checks':hashes},indent=2))
    print(output)


if __name__=='__main__':main()
