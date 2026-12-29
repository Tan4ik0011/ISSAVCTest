"""Current deterministic discovery + byte identity, not another execution run."""
import json,hashlib,os,sys
from pathlib import Path
from dataclasses import asdict
from Backend.checked_gramschmidt import ROOT,GSContext,sha
from Backend.checked_typed_projection import discover_typed_plan,build_typed_candidate
from eval.evaluate_learner_corpus import discovery
def main():
    if not Path('/.dockerenv').exists():raise RuntimeError('isolated runner required')
    rules=json.loads((ROOT/'eval/learner_numeric_corpus/rule-freeze-v2.json').read_text())
    for path,digest in rules['files'].items():
        if sha((ROOT/path).read_bytes())!=digest:raise ValueError('current frozen file changed')
    proof=json.loads(Path('/evidence/typed-projection-final-20261002.json').read_text());manifest=json.loads((ROOT/'eval/typed_projection_coverage/manifest.json').read_text())
    sources={r['id']:(ROOT/r['path']).read_text() for r in manifest['records']};checks=[]
    for record in manifest['records']:
        if sha(sources[record['id']].encode())!=record['sha256']:raise ValueError('proof source changed')
    seen=set()
    for check in proof['verification']:
        key=(check['id'],json.dumps(check['context'],sort_keys=True))
        if key in seen:continue
        seen.add(key);source=sources[check['id']];ctx=GSContext(**check['context']);plan=discover_typed_plan(source,ctx);candidate=build_typed_candidate(source,plan,ctx)
        if asdict(plan)!=check['plan'] or sha(candidate.encode())!=check['candidate_sha256']:raise ValueError('previously executed candidate changed')
        checks.append({'id':check['id'],'context':check['context'],'plan_identical':True,'candidate_bytes_identical':True})
    measured=json.loads(Path('/evidence/typed-measurements-20261002/typed-measurement-summary.json').read_text());timers=[]
    for report in measured['reports']:
        for key,previous in report['candidates'].items():
            ctx=GSContext(**json.loads(key));plan=discover_typed_plan(sources[report['id']],ctx);candidate=build_typed_candidate(sources[report['id']],plan,ctx)
            if asdict(plan)!=previous['plan'] or sha(candidate.encode())!=previous['candidate_sha256']:raise ValueError('previously timed candidate changed')
            timers.append({'id':report['id'],'context':asdict(ctx),'candidate_bytes_identical':True})
    corpus=json.loads((ROOT/'eval/learner_numeric_corpus/manifest.json').read_text());previous=json.loads(Path('/evidence/learner-corpus-20261002/summary.json').read_text())
    findings=[]
    for rec,old in zip(corpus['records'],previous['records']):
        raw=(ROOT/'eval/learner_numeric_corpus'/rec['path']).read_bytes()
        if sha(raw)!=rec['sha256'] or rec['id']!=old['id']:raise ValueError('external source changed')
        new=discovery(raw.decode('utf-8-sig'))
        if new!=old['discovery']:raise ValueError('external finding changed')
        findings.append({'id':rec['id'],'discovery_identical':True,'legal':any(r['legal'] for r in new.values())})
    print(json.dumps({'post_assessment_narrowing':True,'fresh_numeric_executions':0,'fresh_timing_series':0,
        'previous_candidate_evidence_preserved_by_exact_byte_identity':True,'proof_candidates':checks,'timing_candidates':timers,'external_sources':findings},indent=2))
if __name__=='__main__':main()
