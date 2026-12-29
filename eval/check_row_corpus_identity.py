"""Check applicability of v7 evidence after the multiple-region profile fix.

No timings or measured reports are replaced. Recreate candidates from the same
sources/scopes/cases and compare the native dot observer to the frozen version.
"""
import argparse,hashlib,importlib.util,json,os,tempfile
from pathlib import Path
from Backend.egunov_optimizer import NumericExperiment
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_row_batch import build_streaming_verifier
from Backend.leading_vectors_conditions import comparison

ROOT=Path(__file__).resolve().parents[1]
sha=lambda raw:hashlib.sha256(raw).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--reports',required=True);p.add_argument('--output',required=True);args=p.parse_args()
    manifest_path=ROOT/'eval/egunov_numeric_corpus/frozen-50-row-regions-v7.json'
    manifest=json.loads(manifest_path.read_text());snapshot=ROOT/manifest['rule_snapshot']
    spec=importlib.util.spec_from_file_location('Backend.frozen_row_batch_v7',snapshot/'Backend/numeric_row_batch.py')
    frozen=importlib.util.module_from_spec(spec);spec.loader.exec_module(frozen)
    changed=[name for name,value in manifest['rule_files'].items() if sha((ROOT/name).read_bytes())!=value]
    assert set(changed)=={'Backend/egunov_optimizer.py','Backend/numeric_row_batch.py'},changed
    checked=[]
    with tempfile.TemporaryDirectory(prefix='isac-corpus-identity-') as tmp:
        root=Path(tmp);os.chown(root,10002,10002)
        for record in manifest['records']:
            report_path=Path(args.reports)/record['id']/'report.json';report=json.loads(report_path.read_text())
            assert report['manifest_sha256']==sha(manifest_path.read_bytes())
            source=ROOT/record['source']['path'];assert sha(source.read_bytes())==record['source']['sha256']
            exp=NumericExperiment(source,CompilationContext(**record['context']),root/record['id'],function_usr=record['function_usr'])
            assert exp.cases()==record['cases'] and exp.fn['usr']==report['harness']['function_usr']
            profile=next((a['profile'] for a in report['attempts'] if a.get('profile')),None)
            candidates={label:generate() for label,generate in exp.candidate_portfolio(profile)}
            for attempt in report['attempts']:
                assert sha(candidates[attempt['strategy']])==attempt['candidate_sha256']
                if attempt.get('timing'):
                    assert len(exp.row_regions)==1
                    for stats in attempt['timing']['compilers'].values():
                        assert all(comparison(stats['original_samples_us'],stats['optimized_samples_us'])[key]==stats[key] for key in ('status','speedup','speedup_cv','speedup_ci_low'))
                    raw=candidates[attempt['strategy']]
                    old_code,old_source=frozen.build_streaming_verifier(exp,raw,profile,attempt['strategy']);old_bytes=old_source.read_bytes()
                    new_code,new_source=build_streaming_verifier(exp,raw,profile,attempt['strategy'])
                    assert old_code==new_code and old_bytes==new_source.read_bytes()
            checked.append({'id':record['id'],'report_sha256':sha(report_path.read_bytes()),'candidate_count':len(report['attempts'])})
    result={'success':True,'sources_checked':len(checked),'changed_backend_files':changed,
            'current_candidate_bytes_and_scopes_unchanged':True,'timed_native_observer_bytes_unchanged':True,
            'raw_measurements_modified':False,'fresh_measurement':False,'reports':checked}
    Path(args.output).write_text(json.dumps(result,indent=2));print(json.dumps({k:v for k,v in result.items() if k!='reports'}))

if __name__=='__main__':main()
