"""Recheck exact generated code and acceptance facts; never rewrite raw timings."""
import argparse,hashlib,json,os,tempfile
from pathlib import Path
from Backend.numeric_discovery import CompilationContext
from Backend.egunov_optimizer import NumericExperiment
from Backend.leading_vectors_conditions import comparison
from Backend.numeric_row_profile import streaming_row_profile

def main():
    parser=argparse.ArgumentParser();parser.add_argument('report');parser.add_argument('--source',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
    report=json.loads(Path(args.report).read_text());path=Path(args.source)
    with tempfile.TemporaryDirectory(prefix='isac-row-report-check-') as tmp:
        root=Path(tmp);os.chown(root,10002,10002)
        exp=NumericExperiment(path,CompilationContext(('-x','c++','-std=c++17'),str(path.parent),'identity_check'),root/'case')
        profile=next(a['profile'] for a in report['attempts'] if a['strategy']==report['released_variant'])
        output_bytes=1 # Output window sizing is not used by the native observer.
        current,plan=streaming_row_profile(exp,profile,output_bytes,{'batch_count':profile['batch_count']})
        if current is None:raise ValueError('current streaming proof failed: '+str(plan))
        assert report['source_sha256']==hashlib.sha256(exp.raw).hexdigest()
        candidates=dict((label,generate()) for label,generate in exp.candidate_portfolio(profile))
        checked=[]
        for attempt in report['attempts']:
            assert hashlib.sha256(candidates[attempt['strategy']]).hexdigest()==attempt['candidate_sha256']
            if attempt.get('timing'):
                for compiler,stats in attempt['timing']['compilers'].items():
                    new=comparison(stats['original_samples_us'],stats['optimized_samples_us'])
                    assert all(new[k]==stats[k] for k in ('status','speedup','speedup_cv','speedup_ci_low','speedup_ci_high'))
                assert attempt['batch_correctness']['correct']
                assert all(c['observed_banks']==profile['batch_count'] for c in attempt['batch_correctness']['checks'])
            checked.append(attempt['strategy'])
        confirmation=report['independent_confirmation']
        assert confirmation['accepted']
        for stats in confirmation['compilers'].values():
            assert comparison(stats['original_samples_us'],stats['optimized_samples_us'])['status']=='confirmed_gain'
            assert min(*stats['original_samples_us'],*stats['optimized_samples_us'])>=2000
        assert report['selected_source_sha256']==hashlib.sha256(candidates[report['released_variant']]).hexdigest()
        result={'success':True,'report_sha256':hashlib.sha256(Path(args.report).read_bytes()).hexdigest(),
            'source_sha256':report['source_sha256'],'same_current_generated_candidates':checked,
            'current_owned_parameter_roots':all(r['owned_parameter_roots'] for r in exp.row_regions),
            'current_streaming_plan':plan,'confirmation_criterion_recomputed':True,
            'raw_timings_modified':False,'fresh_measurement':False}
        Path(args.output).write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
