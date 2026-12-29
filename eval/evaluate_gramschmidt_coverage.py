"""Frozen semantic coverage evaluation. Run inside isolated benchmark-runner.

Writes checkpoints per source. A rejected/no-gain source always exports its
unchanged original; an exception is an evaluation failure, never a positive.
"""
from dataclasses import asdict
import argparse,difflib,json,sys
from pathlib import Path
from Backend.benchmarker import BenchmarkEngine
from Backend.checked_gramschmidt import ROOT,GSContext,REFERENCE,sha,inspect_gramschmidt,_parse,_tokens
from Backend.gramschmidt_runner import run_gramschmidt_job,select_contexts

DATA=ROOT/'eval/gramschmidt_coverage'
def validate_frozen():
    manifest=json.loads((DATA/'manifest.json').read_text());protocol=json.loads((DATA/'protocol.json').read_text())
    if sha((DATA/'rule-freeze.json').read_bytes())!=manifest['rule_freeze_sha256']: raise ValueError('rule freeze changed')
    freeze=json.loads((DATA/'rule-freeze.json').read_text())
    for path,value in freeze['files'].items():
        if sha((ROOT/path).read_bytes())!=value: raise ValueError('frozen rule/harness changed: '+path)
    if sha((DATA/'protocol.json').read_bytes())!=manifest['protocol_sha256']:raise ValueError('protocol changed')
    for rec in manifest['records']:
        if sha((ROOT/rec['path']).read_bytes())!=rec['sha256']:raise ValueError('frozen source changed: '+rec['id'])
    return manifest,protocol

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='/results');parser.add_argument('--only');parser.add_argument('--resume',action='store_true')
    args=parser.parse_args();out=Path(args.output);out.mkdir(exist_ok=True)
    manifest,protocol=validate_frozen();engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002,performance_samples=31)
    records=[];name='/app/coverage_v1.c';ctx=GSContext('double',32,33,0)
    reference=REFERENCE.read_text();baseline_tokens=_tokens(_parse(reference,ctx,name),name,reference)
    for rec in manifest['records']:
        if args.only and args.only!=rec['id']:continue
        dest=out/(rec['id']+'.json');source=(ROOT/rec['path']).read_text()
        if args.resume and dest.exists():
            record=json.loads(dest.read_text())
            if record['source_sha256']!=rec['sha256'] or record['manifest_sha256']!=sha((DATA/'manifest.json').read_bytes()):raise ValueError('stale checkpoint')
            records.append(record);continue
        before=False
        try: before=_tokens(_parse(source,ctx,name),name,source)==baseline_tokens
        except ValueError: pass
        inspection=inspect_gramschmidt(source,ctx)
        record={**rec,'source_sha256':rec['sha256'],'manifest_sha256':sha((DATA/'manifest.json').read_bytes()),
            'before_v1':{'found':before,'legal':before},'after_v2':inspection,
            'correctly_replaced':False,'confirmed_acceleration':False,'numeric_cases':0,'verification_builds':0,
            'timing_configurations':0,'timing_processes':0,'timing_sample_series':0,'selected_contexts':0}
        if inspection['legal']:
            print(json.dumps({'stage':'source','id':rec['id']}),file=sys.stderr,flush=True)
            report=run_gramschmidt_job(engine,source,protocol)
            if not report['success'] or report['selection']!=select_contexts(report,protocol): raise ValueError('selection mismatch')
            record['report']=report;record['correctly_replaced']=report['validation_passed']
            record['numeric_cases']=sum(r['cases'] for r in report['verification']);record['verification_builds']=len(report['verification'])
            record['timing_configurations']=len({(r['scalar_type'],r['m_capacity'],r['n_capacity'],r['padding'],r['compiler'],r['profile'],r['scope']) for r in report['measurements']})
            record['timing_processes']=len({(r['scalar_type'],r['m_capacity'],r['n_capacity'],r['padding'],r['compiler'],r['run_index']) for r in report['measurements']})
            record['timing_sample_series']=len(report['measurements'])
            record['selected_contexts']=sum(s['selected_variant']=='columns_avx2' for s in report['selection'])
            record['confirmed_acceleration']=bool(record['selected_contexts'])
            for selection in report['selection']:
                c=selection['context'];key=json.dumps(c,sort_keys=True);candidate=report['candidates'][key]
                stem=f"{rec['id']}.{c['scalar_type']}.M{c['m_capacity']}.N{c['n_capacity']}.P{c['padding']}"
                (out/(stem+'.candidate.c')).write_text(candidate['code'])
                selected=candidate['code'] if selection['selected_variant']=='columns_avx2' else source
                (out/(stem+'.selected.c')).write_text(selected)
                (out/(stem+'.diff')).write_text(''.join(difflib.unified_diff(source.splitlines(True),candidate['code'].splitlines(True),fromfile=rec['id']+'.c',tofile=stem+'.candidate.c')))
                (out/(stem+'.context.json')).write_text(json.dumps({**selection,'source_sha256':sha(source.encode()),'selected_sha256':sha(selected.encode()),
                    'plan':candidate['plan'],'compile_flags':GSContext(**c).flags()},indent=2))
        else: (out/(rec['id']+'.selected.c')).write_text(source)
        record['expectation_met']=inspection['legal']==rec['expected_legal']
        dest.write_text(json.dumps(record,indent=2));records.append(record)
        print(json.dumps({'stage':'source_complete','id':rec['id'],'legal':inspection['legal'],'correct':record['correctly_replaced'],'selected_contexts':record['selected_contexts']}),file=sys.stderr,flush=True)
    summary={'schema_version':1,'manifest_sha256':sha((DATA/'manifest.json').read_bytes()),'rule_unchanged':True,'records':[{k:v for k,v in rec.items() if k!='report'} for rec in records]}
    (out/'summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2))
if __name__=='__main__':main()
