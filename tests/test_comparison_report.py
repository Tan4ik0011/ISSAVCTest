import importlib
import pytest

report=importlib.import_module('work.tsvc151-20261011.report_comparison')


def test_exact_intervals_cover_extremes_and_small_sample_uncertainty():
    assert report.exact_interval(0,10)[0]==0
    assert report.exact_interval(0,10)[1]==pytest.approx(1-.025**.1)
    assert report.exact_interval(10,10)[0]==pytest.approx(.025**.1)
    assert report.exact_interval(10,10)[1]==1
    low,high=report.exact_interval(5,10)
    assert low==pytest.approx(1-high) and low<.5<high


def test_paired_exact_test_does_not_use_unpaired_success_totals():
    assert report.paired_test(0,0)==1
    assert report.paired_test(6,0)==pytest.approx(.03125)
    assert report.paired_test(3,3)==1


def fixture():
    profiles=['code_counterexample','metrics_counterexample','adaptive_metrics_counterexample','adaptive_trusted_metrics_counterexample']
    rows=[];docs={}
    for case in range(10):
        for profile in profiles:
            sid=str(case)+profile
            rows.append({'case':str(case),'profile':profile,'session_id':sid,'source_sha256':'source',
                'finished':True,'terminal_reason':'arm_budget_exhausted','comparison_eligible':True})
            docs[sid]={'source_sha256':'source','attempts':[{}]*3}
    return {'runs':rows},{'protocol':'v30','profiles':profiles,'arm_budget':3},docs


def test_zero_success_control_is_complete_but_does_not_prove_absence_of_effect():
    state,plan,docs=fixture();result=report.summarize(state,plan,docs)
    assert result['status']=='complete' and len(result['comparisons'])==3
    assert all(r['bonferroni_p']==1 for r in result['comparisons'])
    assert 'не доказательство отсутствия' in result['conclusion']


@pytest.mark.parametrize('reason',['awaiting_structural_review','infrastructure_failure','paused','source_or_system_failure'])
def test_incomplete_review_or_infrastructure_never_becomes_final_failure(reason):
    state,plan,docs=fixture();state['runs'][0]['terminal_reason']=reason
    if reason=='awaiting_structural_review':
        state['runs'][0]['qualification']={'passed':True,'code_review':'pending'}
    result=report.summarize(state,plan,docs)
    assert result['status']!='complete' and not result['comparisons']
    assert all(r['confidence_interval_95'] is None for r in result['profiles'])


def test_candidate_sha_and_source_are_required_and_multiple_comparisons_adjusted():
    state,plan,docs=fixture()
    for row in state['runs']:
        if row['profile']=='metrics_counterexample' and int(row['case'])<7:
            row.update(terminal_reason='accepted_after_structural_review',qualification={
                'passed':True,'code_review':'accepted','candidate_sha256':'candidate'})
            docs[row['session_id']]['best_correct']={'sha256':'candidate'}
    result=report.summarize(state,plan,docs)
    test=result['comparisons'][0]
    assert test['wins']==7 and test['losses']==0 and test['bonferroni_p']==pytest.approx(.046875)
    row=next(r for r in state['runs'] if r.get('qualification'))
    docs[row['session_id']]['best_correct']['sha256']='other'
    assert report.summarize(state,plan,docs)['status']!='complete'
