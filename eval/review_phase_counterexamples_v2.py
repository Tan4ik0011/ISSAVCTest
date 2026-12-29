"""Second read-only audit: preserve generator failures as native artifacts."""
import json
import os
import tempfile
from pathlib import Path

from Backend.benchmarker import BenchmarkEngine
from Backend.numeric_process import bounded_run
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import prepare_phase, generate_phase_candidate, PhaseRejected


CASES = {
    'temporary_becomes_array_write': r'''#include <stdio.h>
void f(float*x,float*y,int n){for(int i=0;i<n;i++){float t=x[i];t+=y[i];}}
int main(void){float x[32],y[32];for(int i=0;i<32;i++){x[i]=1;y[i]=2;}f(x,y,32);
for(int i=0;i<32;i++)printf("%.0f ",x[i]);puts("");return 0;}
''',
    'mixed_precision_invariant_load': r'''#include <stdio.h>
float f(float*x,int n){float s=0;for(int i=0;i<n;i++)s+=x[0]+16777217.0;return s;}
int main(void){float x[1]={-16777216.0f};printf("%.0f\n",f(x,16));return 0;}
''',
    'mask_reads_changing_accumulator': r'''#include <stdio.h>
float f(float*x,int n){float s=-1;for(int i=0;i<n;i++)if(i!=s)s+=x[i];return s;}
int main(void){float x[16]={2,100};printf("%.0f\n",f(x,16));return 0;}
''',
    'unused_temporary_fp_flags': r'''#include <stdio.h>
#include <fenv.h>
#pragma STDC FENV_ACCESS ON
void f(double*x,double*y,int n){for(int i=0;i<n;i++){double discarded=x[i]*x[i];y[i]=x[i]+1.0;}}
int main(void){double x[32],y[32];for(int i=0;i<32;i++)x[i]=1e308;
feclearexcept(FE_ALL_EXCEPT);f(x,y,32);printf("%d %.0e\n",fetestexcept(FE_OVERFLOW|FE_INVALID),y[0]);return 0;}
''',
    'register_coefficient_address': r'''#include <stdio.h>
void f(float*x,float*y,int n,register float alpha){for(int i=0;i<n;i++)x[i]+=alpha*y[i];}
int main(void){float x[32]={0},y[32]={1};f(x,y,32,2);printf("%.0f\n",x[0]);return 0;}
''',
    'invariant_mask_control': r'''#include <stdio.h>
float f(float*x,int n,int skip){float s=-1;for(int i=0;i<n;i++)if(i!=skip)s+=x[i];return s;}
int main(void){float x[16]={2,100};printf("%.0f\n",f(x,16,1));return 0;}
''',
    'same_point_alias_control': r'''#include <stdio.h>
void f(double*x,double*y,int n){for(int i=0;i<n;i++)x[i]+=y[i];}
int main(void){double x[32];for(int i=0;i<32;i++)x[i]=i+1;f(x,x,32);
for(int i=0;i<32;i++)printf("%.0f ",x[i]);puts("");return 0;}
''',
}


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
        for name, source in CASES.items():
            path = root / 'original.c'
            path.write_text(source)
            result = discover_kernel_patterns(path, CompilationContext(('-x', 'c', '-std=c99'), str(root)))
            assert not result['errors'], result['errors']
            record = dict(case=name, patterns=len(result['patterns']), checks=[], refusals=[])
            plans = []
            for pattern in result['patterns']:
                try:
                    plans.append(prepare_phase(pattern, source))
                except PhaseRejected as exc:
                    record['refusals'].append(str(exc))
            artifact = output / name
            artifact.mkdir(exist_ok=True)
            (artifact / 'patterns.json').write_text(json.dumps(result, indent=2))
            bodies = {'original': source}
            for variant in ('N1', 'N4', 'MVV'):
                if any(variant in p['variants'] for p in plans):
                    bodies[variant] = generate_phase_candidate(source, plans, variant).decode()
            for label, body in bodies.items():
                (artifact / (label + '.c')).write_text(body)
                for compiler in ('gcc', 'clang++'):
                    for mode in ('optimized', 'asan_ubsan', 'forced_fallback'):
                        src = root / (label + '.c')
                        src.write_text(body)
                        exe = root / (label + '-' + compiler + '-' + mode)
                        flags = ['-O3'] if mode == 'optimized' else [
                            '-O1', '-fsanitize=address,undefined', '-fno-sanitize-recover=all']
                        if mode == 'forced_fallback':
                            flags.append('-DISAC_NUMERIC_ORIGINAL=1')
                        command = [compiler, '-x', 'c', '-std=c99', '-mavx2', '-ffp-contract=off',
                                   '-fno-pie', '-no-pie', *flags, str(src), '-lm', '-o', str(exe)]
                        built = bounded_run(engine, command, cwd=root, timeout=60, memory_limit=None)
                        if built.returncode:
                            record['checks'].append(dict(label=label, compiler=compiler, mode=mode,
                                                         build_failed=built.stderr[-2500:]))
                            continue
                        run = bounded_run(engine, [str(exe)], cwd=root, timeout=10, memory_limit=None)
                        record['checks'].append(dict(label=label, compiler=compiler, mode=mode,
                                                     returncode=run.returncode, stdout=run.stdout,
                                                     stderr=run.stderr[-2500:]))
            for check in record['checks']:
                original = next(c for c in record['checks'] if c['label'] == 'original'
                                and c['compiler'] == check['compiler'] and c['mode'] == check['mode'])
                check['matches_original'] = (check.get('returncode') == original.get('returncode') == 0
                                             and check['stdout'] == original['stdout']
                                             and check['stderr'] == original['stderr'])
            records.append(record)
            (artifact / 'report.json').write_text(json.dumps(record, indent=2))
            failures = [dict(label=c['label'], compiler=c['compiler'], mode=c['mode'],
                             stdout=c.get('stdout'), returncode=c.get('returncode'))
                        for c in record['checks'] if not c['matches_original']]
            print(json.dumps(dict(case=name, failures=failures, refusals=record['refusals'])), flush=True)
    (output / 'report.json').write_text(json.dumps(records, indent=2))


if __name__ == '__main__':
    main()
