import copy
import importlib
import pytest
from Backend.candidate_patch import digest

module=importlib.import_module('work.tsvc151-20261011.storage_confirmation_report')


def evidence():
    code='void f(){}';sha=digest(code)
    report={'success':True,'validation_passed':True,'simd_present':True,'measurement_protocol':{'benchmark_storage':'original_global_arrays'},
        'results':[{'config':name,'valid':True,'sample_count':15,'speedup':2.,'speedup_cv':.05,'speedup_ci_low':1.5}
                   for name in ('GCC -O3','Clang -O3')]}
    doc={'source_sha256':'source','best_correct':{'sha256':sha,'source_sha256':'source'},
         'best':{'sha256':sha,'source_sha256':'source','attempt':1,'revision':1,'confirmation':copy.deepcopy(report)},
         'attempts':[{'number':1,'checked_revision':1,'feedback':report,'revisions':[{'number':1,'sha256':sha,'code':code}]}]}
    q={'passed':True,'code_review':'accepted','candidate_sha256':sha,'unique_scenarios':256}
    return doc,q


def test_both_recorded_series_under_original_storage_are_published():
    doc,q=evidence();before=copy.deepcopy(doc);result=module.recorded_confirmation(doc,q)
    assert result['confirmed'] and result['independent_measurements']==2 and doc==before
    assert result['candidate_sha256']==q['candidate_sha256']


@pytest.mark.parametrize('change',[
    lambda d,q:q.update(code_review='pending'),
    lambda d,q:q.update(candidate_sha256='old'),
    lambda d,q:d['best'].update(source_sha256='old'),
    lambda d,q:d['attempts'][0]['revisions'][0].update(code='void different(){}'),
    lambda d,q:d['attempts'][0]['feedback']['results'][0].update(speedup_ci_low=1.),
    lambda d,q:d['best']['confirmation']['results'][1].update(speedup_cv=.2),
    lambda d,q:d['attempts'][0]['feedback']['measurement_protocol'].update(benchmark_storage='adapted'),
    lambda d,q:d['best']['confirmation']['measurement_protocol'].update(benchmark_storage='adapted'),
    lambda d,q:d['attempts'][0].update(checked_revision=2),
])
def test_incomplete_unreviewed_or_unstable_evidence_cannot_inflate_speed_count(change):
    doc,q=evidence();change(doc,q)
    assert module.recorded_confirmation(doc,q) is None
