"""Third read-only audit: scope, aliasing, rebasing and observation."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

from Backend.benchmarker import BenchmarkEngine
from Backend.numeric_process import bounded_run
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import prepare_phase, generate_phase_candidate, generate_phase
from Backend.numeric_row_regions import discover_row_regions, region_candidate
from Backend.numeric_harness import compare_observables
from eval.measure_phase_kernels import lower_pattern


CASES = {
    'qualified_coefficient': ('phase', r'''#include <stdio.h>
double alpha=3;namespace cfg{double alpha=2;}
void f(double*x,double*y,int n){for(int i=0;i<n;i++)x[i]+=cfg::alpha*y[i];}
int main(){alignas(32) double x[32]={0},y[32];for(int i=0;i<32;i++)y[i]=1;f(x,y,32);printf("%.0f\n",x[0]);}
'''),
    'qualified_bound': ('phase', r'''#include <stdio.h>
int n=32;namespace cfg{int n=8;}
void f(double*x,double*y){for(int i=0;i<cfg::n;i++)y[i]=x[i]+1.0;}
int main(){alignas(4096) double x[8]={0};alignas(4096) double y[8]={0};f(x,y);printf("%.0f\n",y[7]);}
'''),
    'dot_user_P_identifiers': ('region', r'''#include <array>
#include <stdio.h>
double f(const std::array<double,16>&Pa,const std::array<double,16>&Pb,int Pn){
 double sum=0;for(int i=0;i<Pn;i++)sum+=Pa[i]*Pb[i];return sum;}
int main(){std::array<double,16>x{},y{};x.fill(1);y.fill(2);printf("%.0f\n",f(x,y,16));}
'''),
    'row_local_coefficient_scope': ('region', r'''#include <stdio.h>
double scale=1.0;
void f(double*matrix,const double*vector,int rows,int lda,int start,int n,double gamma){
 for(int row=0;row<rows;row++){
  double scale=gamma;double dot=0.0;
  for(int i=start;i<n;i++)dot+=matrix[row*lda+i]*vector[i];
  dot*=scale;
  for(int i=start;i<n;i++)matrix[row*lda+i]-=dot*vector[i];
 }}
int main(){alignas(32) double a[32],v[16];for(int i=0;i<32;i++)a[i]=1;
 for(int i=0;i<16;i++)v[i]=0.125;f(a,v,2,16,0,16,0.5);printf("%.3f\n",a[0]);}
'''),
}


def run_bodies(engine, root, artifact, bodies):
    checks = []
    for label, body in bodies.items():
        (artifact / (label + '.cpp')).write_text(body)
        for compiler in ('g++', 'clang++'):
            for mode in ('optimized', 'asan_ubsan', 'forced_fallback'):
                path = root / (label + '.cpp')
                path.write_text(body)
                exe = root / (label + '-' + compiler + '-' + mode)
                flags = ['-O3'] if mode == 'optimized' else [
                    '-O1', '-fsanitize=address,undefined', '-fno-sanitize-recover=all']
                if mode == 'forced_fallback':
                    flags.append('-DISAC_NUMERIC_ORIGINAL=1')
                built = bounded_run(engine, [compiler, '-std=c++17', '-mavx2', '-ffp-contract=off',
                                             '-fno-pie', '-no-pie', *flags, str(path), '-lm', '-o', str(exe)],
                                    cwd=root, timeout=60, memory_limit=None)
                check = dict(label=label, compiler=compiler, mode=mode)
                if built.returncode:
                    check['build_failed'] = built.stderr[-2500:]
                else:
                    run = bounded_run(engine, [str(exe)], cwd=root, timeout=10, memory_limit=None)
                    check.update(returncode=run.returncode, stdout=run.stdout, stderr=run.stderr[-3000:])
                checks.append(check)
    for check in checks:
        original = next(c for c in checks if c['label'] == 'original'
                        and c['compiler'] == check['compiler'] and c['mode'] == check['mode'])
        check['matches_original'] = (check.get('returncode') == original.get('returncode') == 0
                                     and check['stdout'] == original['stdout'] and check['stderr'] == original['stderr'])
    return checks


def extracted_body(kernel, initializers):
    dtype = kernel['dtype']
    bank = f'struct Bank{{{dtype}*v[{len(kernel["layout"])}];{dtype} out[{max(1,kernel["outputs_count"])}]{{}};}};'
    print_result = ('printf("%.0f\\n",kb_bank.out[0]);' if kernel['outputs_count'] else
                    f'printf("%.0f\\n",kb_bank.v[{len(kernel["layout"])-1}][kb_n-1]);')
    base = ('#include <immintrin.h>\n#include <stdint.h>\n#include <stdio.h>\n' + bank +
            '\nint main(){int kb_n=' + str(kernel['length']) + ';' + initializers +
            kernel['declarations'] + '\nBODY\n' + kernel['outputs'] + print_result + '}')
    return {variant: base.replace('BODY', kernel['loop'] if variant == 'original' else
                                 generate_phase(kernel['loop'], kernel['plan'], variant))
            for variant in ('original', *kernel['plan']['variants'])}


def main():
    if not Path('/.dockerenv').exists():
        raise RuntimeError('isolated runner required')
    output = Path('/results')
    output.mkdir(exist_ok=True)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    records = []
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        os.chown(root, 10002, 10002)
        context = CompilationContext(('-x', 'c++', '-std=c++17'), str(root))
        for name, (route, source) in CASES.items():
            path = root / 'input.cpp'
            path.write_text(source)
            artifact = output / name
            artifact.mkdir(exist_ok=True)
            bodies = {'original': source}
            if route == 'phase':
                result = discover_kernel_patterns(path, context)
                assert not result['errors'], result
                plans = [prepare_phase(p, source) for p in result['patterns']]
                assert len(plans) == 1
                for v in plans[0]['variants']:
                    bodies[v] = generate_phase_candidate(source, plans, v).decode()
                (artifact / 'patterns.json').write_text(json.dumps(result, indent=2))
            else:
                regions, refusals = discover_row_regions(path, context)
                assert len(regions) <= 1, refusals
                for v in ('N1', 'N4', 'MVV') if regions else ():
                    bodies[v] = region_candidate(source, regions[0], v).decode()
            checks = run_bodies(engine, root, artifact, bodies)
            record = dict(case=name, checks=checks)
            if route == 'region':
                record.update(offered=bool(regions), refusals=refusals)
            records.append(record)
            (artifact / 'report.json').write_text(json.dumps(record, indent=2))
            print(json.dumps(dict(case=name, mismatches=sum(not c['matches_original'] for c in checks),
                                  baseline=[c['stdout'] for c in checks if c['label']=='original' and c['mode']=='optimized'])), flush=True)

        adapted_cases = {
            'extracted_alias_dependency': (
                'void f(double*x,int n){for(int i=1;i<n;i++)x[i]+=x[i-1];}', 16,
                'double prev[16],next[16];for(int i=0;i<16;i++){prev[i]=i+1;next[i]=i+2;}Bank kb_bank{{prev,next}};',
                'double x[17];for(int i=0;i<17;i++)x[i]=i+1;f(x,17);printf("%.0f\\n",x[16]);'),
            'extracted_mask_rebasing': (
                'double f(double*x,int n){double s=0;for(int i=2;i<n;i++)if(i!=4)s+=x[i];return s;}', 6,
                'double x[6]={3,4,5,6,7,8};Bank kb_bank{{x}};',
                'double x[8]={1,2,3,4,5,6,7,8};printf("%.0f\\n",f(x,8));'),
        }
        for name, (source, length, initializers, original_main) in adapted_cases.items():
            path = root / 'input.cpp'
            path.write_text(source)
            result = discover_kernel_patterns(path, context)
            assert len(result['patterns']) == 1, result
            kernel = lower_pattern(result['patterns'][0], source, length)
            # Isolate address/range changes from the benchmark's chosen seed.
            kernel['declarations'] = kernel['declarations'].replace('(double)(0.125)', '(double)(0)')
            artifact = output / name
            artifact.mkdir(exist_ok=True)
            (artifact / 'lowered-loop.txt').write_text(kernel['loop'])
            bodies = extracted_body(kernel, initializers)
            checks = run_bodies(engine, root, artifact, bodies)
            source_program = '#include <stdio.h>\n' + source + '\nint main(){' + original_main + '}'
            path.write_text(source_program)
            source_patterns = discover_kernel_patterns(path, context)
            source_plans = [prepare_phase(p, source_program) for p in source_patterns['patterns']]
            assert len(source_plans) == 1
            source_bodies = {'original': source_program}
            for variant in source_plans[0]['variants']:
                source_bodies[variant] = generate_phase_candidate(source_program, source_plans, variant).decode()
            source_artifact = artifact / 'source'
            source_artifact.mkdir(exist_ok=True)
            source_checks = run_bodies(engine, root, source_artifact, source_bodies)
            record = dict(case=name, checks=checks, source_checks=source_checks, layout=kernel['layout'],
                          source_output=source_checks[0]['stdout'], extracted_output=checks[0]['stdout'])
            (artifact / 'adapted-original.cpp').write_text(bodies['original'])
            records.append(record)
            (artifact / 'report.json').write_text(json.dumps(record, indent=2))
            print(json.dumps(dict(case=name, source=record['source_output'], extracted=record['extracted_output'],
                                  adapted_candidates_agree=all(c['matches_original'] for c in checks))), flush=True)

        reference = 'ISAC_BEFORE\nF64:0x1p+0\nISAC_CALL\nF64:-0x0p+0\nENV:0:0\nISAC_AFTER\nF64:0x1p+0\n'
        candidate = reference.replace('F64:-0x0p+0', 'F64:0x0p+0')
        observed = compare_observables(reference, candidate)
        records.append(dict(case='production_return_zero_sign', reference=reference, candidate=candidate,
                            verifier_result=observed))
        print(json.dumps(dict(case='production_return_zero_sign', verifier_result=observed)), flush=True)
    (output / 'report.json').write_text(json.dumps(records, indent=2))


if __name__ == '__main__':
    main()
