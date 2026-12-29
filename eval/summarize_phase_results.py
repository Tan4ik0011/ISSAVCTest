"""Join v10's 20 new phase checks with the byte-identical dot proof in v9."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    manifest=json.loads((ROOT/'eval/egunov_numeric_corpus/frozen-50.json').read_text(encoding='utf-8'))
    review=json.loads((ROOT/'work/egunov-prospects-20261003.json').read_text(encoding='utf-8'))
    wanted={r['id'] for r in review['records'] if r['structural_shortlist'] or r['conditional_structure_only']}
    equivalence_path=ROOT/'work/phase-generators-v1/unchanged-dot-v9-v10.json'
    equivalence=json.loads(equivalence_path.read_text(encoding='utf-8'));assert equivalence['source_scopes_cases_candidates_native_observer_unchanged']
    records=[]
    for row in manifest['records']:
        if row['id'] not in wanted:continue
        version=9 if row['id']=='internet-01' else 10
        report_path=ROOT/f'work/egunov-phases-v{version}'/row['id']/'report.json'
        report=json.loads(report_path.read_text(encoding='utf-8'))
        assert sha(ROOT/row['source']['path'])==row['source']['sha256']==report['source_sha256']
        assert report['cases']==row['cases'] and report['harness']['function_usr']==row['function_usr']
        if version==9:assert sha(report_path)==equivalence['report_sha256']
        checked=[]
        for attempt in report['attempts']:
            proof=attempt['correctness'];activity=proof.get('phase_activity',{})
            hit_by_compiler={c:sum(x.get('fast_hits',0) or 0 for x in activity.get('checks',[]) if x['compiler']==c) for c in ('GCC','Clang')}
            row_hit=any(x.get('fast_calls',0) for x in (attempt.get('batch_correctness') or {}).get('checks',[]) if x.get('mode')!='forced_fallback')
            checked.append({'variant':attempt['strategy'],'correct':proof['correct'],'reason':proof.get('reason'),
                            'vector_blocks_by_compiler':hit_by_compiler,
                            'exercised':proof['correct'] and (any(hit_by_compiler.values()) or row_hit),
                            'timed_beyond_llc':bool(attempt.get('timing')),
                            'accepted':bool(attempt.get('timing',{}).get('accepted')) if attempt.get('timing') else False})
        records.append({'id':row['id'],'version':version,'source':row['source']['path'],'report_sha256':sha(report_path),
                        'generator_available':bool(report['row_regions']) or any(p.get('generator_available') for p in report['kernel_patterns']['patterns']),
                        'baseline_qualified':report['baseline']['qualified'],
                        'frozen_qualification_unchanged':report.get('frozen_case_qualification_unchanged'),
                        'verified':any(a['correct'] for a in checked),'vector_path_exercised':any(a['exercised'] for a in checked),
                        'released':report['released_variant'],'profile_reason':report['profile_planning'].get('reason'),'attempts':checked})
    assert len(records)==21
    counts={'sources':21,'generator_available':sum(r['generator_available'] for r in records),
            'verified':sum(r['verified'] for r in records),'vector_path_exercised':sum(r['vector_path_exercised'] for r in records),
            'verified_scalar_only_inputs':sum(r['verified'] and not r['vector_path_exercised'] for r in records),
            'not_verified':sum(not r['verified'] for r in records),'confirmed_external_gains':sum(r['released']!='original' for r in records)}
    output=ROOT/'work/phase-generators-v1/final-corpus-summary.json'
    output.write_text(json.dumps({'counts':counts,'provenance':{'timed_dot_unchanged':equivalence,
        'new_phase_checks':'v10; 20 unchanged frozen scopes; dot timing reused from v9 after exact candidate/observer equivalence check',
        'control_not_in_external_counts':True},'records':records},indent=2))
    print(json.dumps(counts))


if __name__=='__main__':main()
