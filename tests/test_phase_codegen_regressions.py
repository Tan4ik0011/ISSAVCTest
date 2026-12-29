"""Counterexamples from the phase-generator review, including real SIMD use."""
import re
import shutil
import subprocess

import pytest

from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import (
    generate_phase_candidate, instrument_phase_code, prepare_phase,
)
from eval.review_phase_counterexamples import CASES


EXPANDED = {
    'unsigned_nonwrapping_offset': CASES['unsigned_index_wrap'].replace(
        'double a[8]={0},b[8]={1,2,3,4,5,6,7,8};f(a,b,8,UINT_MAX)',
        'double a[80]={0},b[80]={1,2,3,4,5,6,7,8};f(a,b,65,2)'),
    'masked_first_longer': CASES['masked_first_address'].replace(
        'double x[7]={1,2,3,4,5,6,7},s=0;for(int i=0;i<8;i++)',
        'double x[34]={1,2,3,4,5,6,7},s=0;for(int i=0;i<35;i++)'),
}


def repeated(dtype):
    large = '1e20f' if dtype == 'float' else '1e200'
    return f'''#include <stdio.h>
{dtype} f({dtype}*x,{dtype}*y,int n){{{dtype} s=3;
 for(int i=0;i<n;i++){{s+=x[i];s-=y[i];s+=x[i];s-=y[i];}}return s;}}
int main(void){{{dtype} x[90],y[90];for(int q=0;q<90;q++){{x[q]={large};y[q]={large};}}
 for(int n=0;n<66;n++)printf("%.17g\\n",(double)f(x+1,y+1,n));return 0;}}
'''


def negate(dtype):
    integer, size = ('uint32_t', 4) if dtype == 'float' else ('uint64_t', 8)
    bits = ('0U,0x80000000U,0x3f800000U,0xbf800000U,0x7f800000U,0xff800000U,0x7fc01234U,0x7f801234U'
            if dtype == 'float' else
            '0ULL,0x8000000000000000ULL,0x3ff0000000000000ULL,0xbff0000000000000ULL,'
            '0x7ff0000000000000ULL,0xfff0000000000000ULL,0x7ff8000000001234ULL,0x7ff0000000001234ULL')
    return f'''#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <fenv.h>
void f({dtype}*x,{dtype}*y,int n){{for(int i=0;i<n;i++)y[i]=-x[i];}}
int main(void){{{integer} bits[8]={{{bits}}};{dtype} x[90],y[90];
 for(int q=0;q<90;q++)memcpy(x+q,bits+q%8,{size});
 for(int n=0;n<66;n++){{memset(y,0,sizeof(y));feclearexcept(FE_ALL_EXCEPT);f(x+1,y+1,n);
 int flags=fetestexcept(FE_ALL_EXCEPT);printf("%d ",flags);
 for(int q=0;q<90;q++){{{integer} u;memcpy(&u,y+q,{size});printf("%016llx ",(unsigned long long)u);}}puts("");}}return 0;}}
'''


EXPANDED.update({f'repeated_{t}': repeated(t) for t in ('float', 'double')})
EXPANDED.update({f'negate_special_{t}': negate(t) for t in ('float', 'double')})
SOURCES = {**CASES, **EXPANDED}


@pytest.mark.parametrize('case', SOURCES)
@pytest.mark.parametrize('compiler', ['gcc', 'clang++'])
@pytest.mark.parametrize('sanitized', [False, True])
def test_counterexamples_match_original_and_exercise_safe_paths(tmp_path, case, compiler, sanitized):
    if not shutil.which(compiler):
        pytest.skip('native toolchain required')
    source = SOURCES[case]
    path = tmp_path / 'original.c'
    path.write_text(source)
    result = discover_kernel_patterns(path, CompilationContext(('-x', 'c', '-std=c99'), str(tmp_path)))
    assert not result['errors']
    plans = [prepare_phase(p, source) for p in result['patterns']]
    assert len(plans) == 1
    if case.startswith('repeated'):
        assert plans[0]['requires_ordered_reduction']
    variants = plans[0]['variants']
    bodies = [('original', source)]
    for variant in variants:
        candidate = generate_phase_candidate(source, plans, variant).decode()
        candidate = instrument_phase_code(candidate, source, 'test_fast', 'test_fallback')
        candidate = 'static unsigned long test_fast,test_fallback;\n' + candidate
        end = candidate.rfind('return 0;')
        candidate = candidate[:end] + 'fprintf(stderr,"ACTIVITY:%lu\\n",test_fast);' + candidate[end:]
        bodies.extend([(variant, candidate), (variant + '_fallback', candidate)])
    expected = None
    for label, body in bodies:
        path = tmp_path / (label + '.c')
        path.write_text(body)
        exe = tmp_path / label
        flags = ['-O1', '-fsanitize=address,undefined', '-fno-sanitize-recover=all'] if sanitized else ['-O3']
        cmd = [compiler, '-x', 'c', '-std=c99', '-mavx2', '-ffp-contract=off', '-fno-pie', '-no-pie', *flags]
        if label.endswith('_fallback'):
            cmd.append('-DISAC_NUMERIC_ORIGINAL=1')
        built = subprocess.run([*cmd, str(path), '-lm', '-o', str(exe)], capture_output=True, text=True)
        assert built.returncode == 0, built.stderr
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        if expected is None:
            expected = run.stdout
        else:
            assert run.stdout == expected, (case, label, run.stdout, expected)
            match = re.fullmatch(r'ACTIVITY:(\d+)\n', run.stderr)
            assert match, run.stderr
            fast = int(match[1])
            if label.endswith('_fallback') or case == 'unsigned_index_wrap':
                assert fast == 0
            else:
                assert fast > 0, (case, label)
