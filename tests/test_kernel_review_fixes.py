"""Native counterexamples from the second and third generator reviews."""
import shutil
import subprocess

import pytest

from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import PhaseRejected, prepare_phase, generate_phase_candidate
from Backend.numeric_row_regions import discover_row_regions, region_candidate
from Backend.numeric_harness import compare_observables, compare_numeric_console_line
from eval.measure_phase_kernels import lower_pattern, touched_elements
from eval.review_phase_counterexamples_v2 import CASES as V2
from eval.review_kernel_counterexamples_v3 import CASES as V3, extracted_body


def patterns(tmp_path, source, language='c++'):
    path = tmp_path / ('input.cpp' if language == 'c++' else 'input.c')
    path.write_text(source)
    context = CompilationContext(('-x', language, '-std=c++17' if language == 'c++' else '-std=c99'), str(tmp_path))
    result = discover_kernel_patterns(path, context)
    assert not result['errors'], result
    return result['patterns'], path, context


@pytest.mark.parametrize('case', ['temporary_becomes_array_write', 'unused_temporary_fp_flags'])
def test_unrepresented_statements_are_refused(tmp_path, case):
    found, _, _ = patterns(tmp_path, V2[case], 'c')
    assert not found


@pytest.mark.parametrize('tail', ['t=y[i];', 't+=y[i];', 't-=y[i];'])
def test_temporary_lvalues_never_become_memory_lvalues(tmp_path, tail):
    source = 'void f(float*x,float*y,int n){for(int i=0;i<n;i++){float t=x[i];'+tail+'}}'
    found, _, _ = patterns(tmp_path, source, 'c')
    assert not found


def test_temporary_fp_evaluation_cannot_move_into_a_mask(tmp_path):
    source = 'double f(double*x,int n,int skip){double s=0;for(int i=0;i<n;i++){double t=x[i]*x[i];if(i!=skip)s+=t;}return s;}'
    found, _, _ = patterns(tmp_path, source)
    assert not found


@pytest.mark.parametrize('case,reason', [
    ('mixed_precision_invariant_load', 'mixed intermediate precision'),
    ('mask_reads_changing_accumulator', 'mask reads a changing'),
])
def test_unsafe_plans_are_refused(tmp_path, case, reason):
    found, _, _ = patterns(tmp_path, V2[case], 'c')
    assert len(found) == 1
    with pytest.raises(PhaseRejected, match=reason):
        prepare_phase(found[0], V2[case])


ALIAS = '''#include <stdio.h>
void f(double*x,int n){for(int i=1;i<n;i++)x[i]+=x[i-1];}
int main(){double x[17];for(int j=0;j<17;j++)x[j]=j+1;f(x,17);printf("%.0f\\n",x[16]);}
'''
MASK = 'double f(double*x,int n){double s=0;for(int i=2;i<n;i++)if(i!=4)s+=x[i];return s;}'


def test_extraction_keeps_shared_buffer_dependencies_by_refusal(tmp_path):
    found, _, _ = patterns(tmp_path, ALIAS)
    assert len(found) == 1
    assert prepare_phase(found[0], ALIAS)['variants'] == ['N1', 'N4', 'MVV']
    with pytest.raises(PhaseRejected, match='shared-buffer'):
        lower_pattern(found[0], ALIAS, 16)


def test_extraction_does_not_turn_a_broadcast_into_a_stream(tmp_path):
    source = 'double f(double*x,int n){double s=0;for(int i=0;i<n;i++)s+=x[0];return s;}'
    found, _, _ = patterns(tmp_path, source)
    with pytest.raises(PhaseRejected, match='broadcast'):
        lower_pattern(found[0], source)


def test_dynamic_mask_start_needs_a_logical_coordinate_model(tmp_path):
    source = MASK.replace('int n)', 'int n,int start)').replace('i=2;', 'i=start;')
    found, _, _ = patterns(tmp_path, source)
    with pytest.raises(PhaseRejected, match='constant logical start'):
        lower_pattern(found[0], source)


@pytest.mark.parametrize('condition,expected', [('i<n',6),('i<=n',5)])
def test_mask_bound_parameter_keeps_its_range_role(tmp_path, condition, expected):
    source = MASK.replace('i<n',condition).replace('i!=4','i!=n')
    found, _, _ = patterns(tmp_path, source)
    kernel = lower_pattern(found[0], source, 6)
    assert touched_elements(kernel) == expected


NATIVE = {
    'register': ('c', V2['register_coefficient_address'], 'phase'),
    'mask_control': ('c', V2['invariant_mask_control'], 'phase'),
    'same_point_alias': ('c', V2['same_point_alias_control'], 'phase'),
    'qualified_coefficient': ('c++', V3['qualified_coefficient'][1], 'phase'),
    'qualified_bound': ('c++', V3['qualified_bound'][1], 'phase'),
    'qualified_P_coefficient': ('c++', V3['qualified_coefficient'][1].replace('alpha','Palpha'), 'phase'),
    'dot_user_P_identifiers': ('c++', V3['dot_user_P_identifiers'][1], 'region'),
    'dot_user_P_accumulator': ('c++', V3['dot_user_P_identifiers'][1].replace('sum','Ps0'), 'region'),
    'shared_buffer_original': ('c++', ALIAS, 'phase'),
    'extracted_mask': ('c++', MASK, 'extracted'),
}


@pytest.mark.parametrize('case', NATIVE)
@pytest.mark.parametrize('driver', ['g++', 'clang++'])
@pytest.mark.parametrize('sanitized', [False, True])
def test_native_candidates_match_and_forced_original_survives(tmp_path, case, driver, sanitized):
    if not shutil.which(driver):
        pytest.skip('native toolchain required')
    language, source, route = NATIVE[case]
    found, path, context = patterns(tmp_path, source, language)
    bodies = {'original': source}
    if route == 'region':
        regions, refusals = discover_row_regions(path, context)
        assert len(regions) == 1, refusals
        for variant in ('N1', 'N4', 'MVV'):
            bodies[variant] = region_candidate(source, regions[0], variant).decode()
    elif route == 'extracted':
        assert len(found) == 1
        kernel = lower_pattern(found[0], source, 6)
        assert kernel['logical_start'] == 2
        assert touched_elements(kernel) == 5
        kernel['declarations'] = kernel['declarations'].replace('(double)(0.125)', '(double)(0)')
        bodies = extracted_body(kernel, 'double x[6]={3,4,5,6,7,8};Bank kb_bank{{x}};')
    else:
        assert len(found) == 1
        plans = [prepare_phase(found[0], source)]
        if case == 'register':
            assert not next(iter(plans[0]['invariants'].values()))['addressable']
        for variant in plans[0]['variants']:
            bodies[variant] = generate_phase_candidate(source, plans, variant).decode()
    expected = None
    for label, body in bodies.items():
        for forced in ([False] if label == 'original' else [False, True]):
            path.write_text(body)
            exe = tmp_path / 'program'
            flags = ['-O1', '-fsanitize=address,undefined', '-fno-sanitize-recover=all'] if sanitized else ['-O3']
            if forced:flags.append('-DISAC_NUMERIC_ORIGINAL=1')
            built = subprocess.run([driver, '-x', language, '-std=c++17' if language == 'c++' else '-std=c99',
                                    '-mavx2', '-ffp-contract=off', '-fno-pie', '-no-pie', *flags,
                                    str(path), '-lm', '-o', str(exe)], capture_output=True, text=True)
            if built.returncode:pytest.fail(f'{case}/{label}:\n{built.stderr}')
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            assert run.returncode == 0, (case, label, run.stderr)
            assert not run.stderr, run.stderr
            if expected is None:expected = run.stdout
            assert run.stdout == expected, (case, label, forced, run.stdout, expected)
    if route == 'extracted':assert expected == '28\n'
    if case == 'shared_buffer_original':assert expected == '153\n'


@pytest.mark.parametrize('precision', ['F32', 'F64'])
@pytest.mark.parametrize('left,right', [('-0x0p+0','0x0p+0'), ('0x0p+0','-0x0p+0')])
def test_observer_detects_zero_sign(precision, left, right):
    header = 'ISAC_BEFORE\nISAC_CALL\n'
    suffix = '\nISAC_AFTER\n'
    result = compare_observables(header+precision+':'+left+suffix, header+precision+':'+right+suffix)
    assert not result['correct']
    assert result['reason'] == 'signed_zero_changed'


def test_console_zero_sign_and_regular_tolerance():
    assert not compare_numeric_console_line('value -0.0', 'value 0.0')
    assert not compare_numeric_console_line('value 0.0', 'value -0.0')
    assert compare_numeric_console_line('value 1.000000000001', 'value 1.0')


def test_cpp_register_reference_still_requires_alias_guard(tmp_path):
    source='void f(double*x,double*y,int n,register double& alpha){for(int i=0;i<n;i++)x[i]+=alpha*y[i];}'
    path=tmp_path/'input.cpp';path.write_text(source)
    result=discover_kernel_patterns(path,CompilationContext(('-x','c++','-std=c++14'),str(tmp_path)))
    assert not result['errors']
    assert len(result['patterns'])==1
    plan=prepare_phase(result['patterns'][0],source)
    assert next(iter(plan['invariants'].values()))['addressable']
    assert '&(alpha)' in generate_phase_candidate(source,[plan],'N1').decode()
