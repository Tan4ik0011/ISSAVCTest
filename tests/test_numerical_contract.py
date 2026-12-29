import copy
import math
from pathlib import Path
import pytest
from Backend.numerical_contract import contract,validate,compare,STRICT_FLAGS,RELAXED_FLAGS


@pytest.mark.parametrize('reference,candidate,expected',[
    (1.,1.00001,True),(1.,1.01,False),(float('nan'),float('nan'),True),
    (float('nan'),1.,False),(1.,float('nan'),False),(float('inf'),float('inf'),True),
    (float('inf'),float('-inf'),False),(float('inf'),1.,False),(1.,float('inf'),False),
    (-0.,-0.,True),(-0.,0.,False),(0.,-0.,False),(0.,1e-7,False),
    (1e-7,0.,True)])
def test_frozen_contract_boundaries_and_special_values(reference,candidate,expected):
    assert compare(reference,candidate) is expected


def test_strict_contract_and_modified_contract_are_not_silently_relaxed():
    assert not compare(1.,1.0000001,'strict')
    c=contract('tolerance');assert validate(c)==c
    altered=copy.deepcopy(c);altered['atol']=1.
    with pytest.raises(ValueError):validate(altered)
    assert '-ffast-math' not in RELAXED_FLAGS and '-fno-finite-math-only' in RELAXED_FLAGS
    assert contract('strict')['candidate_flags']==list(STRICT_FLAGS)


def test_native_split_tu_keeps_special_checks_strict(tmp_path):
    from Backend.numerical_tsvc import execute
    from Backend.benchmarker import BenchmarkEngine,CompilerConfig
    from Backend.tsvc_context import source_case
    source=Path('eval/tsvc151/sources/vpvtv.cpp').read_text()
    engine=BenchmarkEngine(sandbox_uid=None,sandbox_gid=None,performance_samples=15)
    c=CompilerConfig('GCC -O3','g++',STRICT_FLAGS)
    result=execute(engine,source,source,source_case(source),c,contract('tolerance'),
        [['40','1','17','6','2'],['40','1','17','49','2']],['isolated_nan','isolated_negative_zero'],independent_specials=True)
    assert result['cases'] and all('special_mismatches' in x for x in result['cases'])
    # Compare an intentionally wrong non-NaN output against a strict NaN oracle.
    wrong=source.replace('a[i] += b[i] * c[i];','a[i] = 0.0f;')
    rejected=execute(engine,source,wrong,source_case(source),c,contract('tolerance'),
        [['40','1','17','6','2']],['isolated_nan'],independent_specials=True)
    assert not rejected['valid'] and rejected['cases'][0]['special_mismatches']>0


def test_native_error_is_measured_even_when_within_tolerance():
    from Backend.numerical_tsvc import execute,summary
    from Backend.benchmarker import BenchmarkEngine,CompilerConfig
    from Backend.tsvc_context import source_case
    source=Path('eval/tsvc151/sources/vpvtv.cpp').read_text()
    changed=source.replace('a[i] += b[i] * c[i];','a[i] += b[i] * c[i] + 0.000001f;')
    row=execute(BenchmarkEngine(),source,changed,source_case(source),CompilerConfig('GCC -O3','g++',STRICT_FLAGS),
        contract('tolerance'),[['40','0','17','0','0']],['finite'])
    metrics=summary([row])
    assert row['valid'] and metrics['max_abs_error']>0 and metrics['max_normalized_error']<=1.
    assert metrics['max_rel_error']>0


def test_original_storage_split_tu_links_real_global_arrays():
    from Backend.numerical_tsvc import execute
    from Backend.benchmarker import BenchmarkEngine,CompilerConfig
    from Backend.tsvc_context import source_case
    source=Path('eval/tsvc151/sources/vpvtv.cpp').read_text()
    row=execute(BenchmarkEngine(),source,source,source_case(source),CompilerConfig('GCC -O3','g++',STRICT_FLAGS),
        contract('tolerance'),[['32000','0','17','0','0']],['same_relaxation_storage'],timing=True,relaxed_reference=True)
    assert row['valid'] and row['sample_count']>=15


def test_native_global_storage_specials_are_checked_against_strict_oracle():
    from Backend.numerical_tsvc import execute
    from Backend.benchmarker import BenchmarkEngine,CompilerConfig
    from Backend.tsvc_context import source_case
    source=Path('eval/tsvc151/sources/vpvtv.cpp').read_text()
    wrong=source.replace('a[i] += b[i] * c[i];','a[i] = 0.0f;')
    args=[['40','0','17','6','2']]
    config=CompilerConfig('GCC -O3','g++',STRICT_FLAGS)
    result=execute(BenchmarkEngine(),source,wrong,source_case(source),config,contract('tolerance'),
        args,['original_global_isolated_nan'],globals=True,independent_specials=True)
    assert not result['valid'] and result['cases'][0]['special_mismatches']>0


def test_global_failure_blocks_candidate_or_speed_and_remains_in_error_summary(monkeypatch):
    import Backend.numerical_tsvc as numeric
    from types import SimpleNamespace
    from Backend.benchmarker import CompilerConfig
    source=Path('eval/tsvc151/sources/vpvtv.cpp').read_text()
    for fail_candidate,fail_baseline in [(True,False),(False,True)]:
        calls=[]
        def fake_execute(engine,original,candidate,case,config,numerical,args,ids,**kwargs):
            calls.append(kwargs)
            baseline=candidate==original
            failed=kwargs.get('globals') and (fail_baseline if baseline else fail_candidate)
            return {'valid':not failed,'cases':[{'case_id':ids[0],'max_abs_diff':1. if failed else 0.}],
                    'sample_count':15}
        monkeypatch.setattr(numeric,'execute',fake_execute)
        monkeypatch.setattr(numeric,'verification_cases',lambda *a:[('finite',['40','1','17','0','0'])])
        engine=SimpleNamespace(sanitizer_flags=[('ASan',()),('UBSan',())],
            configs=[CompilerConfig('GCC -O3','g++',STRICT_FLAGS)],performance_samples=15)
        result=numeric.run(engine,source,source+'\n// candidate',{},contract('tolerance'))
        assert result['validation_passed'] is (not fail_candidate)
        assert result['speed_baseline_contract_passed'] is (not fail_baseline)
        assert result['results'][0]['valid'] is False
        assert bool(result['numerical_error']['max_abs_error']) is fail_candidate
        assert result['original_global_contract_checks']
