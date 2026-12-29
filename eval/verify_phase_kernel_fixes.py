"""Requalify the 14 extracted-kernel sources after fixes, without timing."""
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

from Backend.benchmarker import BenchmarkEngine
from Backend.numeric_process import bounded_run
from Backend.row_portfolio_harness import llc_size_bytes
from eval.measure_phase_kernels import build_harness, collect_patterns, lower_pattern, touched_elements


def main():
    if not Path('/.dockerenv').exists():
        raise RuntimeError('isolated runner required')
    output = Path('/results')
    output.mkdir(exist_ok=True)
    engine = BenchmarkEngine(sandbox_uid=10002, sandbox_gid=10002)
    records, previous = [], {}
    llc = llc_size_bytes()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        os.chown(root, 10002, 10002)
        for item in collect_patterns():
            p = item['pattern']
            key = item['id'] + '-' + str(p['loop_offset'])
            kernel = lower_pattern(p, item['source_code'], 4096, column_stride=4096)
            code = build_harness(kernel)
            sha = hashlib.sha256(code.encode()).hexdigest()
            artifact = output / key
            artifact.mkdir(exist_ok=True)
            (artifact / 'kernel.cpp').write_text(code)
            touched = touched_elements(kernel) * (4 if kernel['dtype'] == 'float' else 8)
            count = math.ceil(4 * llc / touched)
            record = dict(key=key, id=item['id'], harness_sha256=sha, length=4096,
                          batch_count=count, touched_bytes=count*touched, llc_bytes=llc,
                          new_timings=False, checks=[])
            if sha in previous:
                record.update(reused_identical_harness_from=previous[sha]['key'],
                              checks=previous[sha]['checks'])
            else:
                src = root / 'kernel.cpp'
                src.write_text(code)
                for compiler, driver in [('GCC', 'g++'), ('Clang', 'clang++')]:
                    for mode in ('optimized', 'asan_ubsan', 'forced_fallback'):
                        exe = root / f'{compiler}-{mode}'
                        flags = ['-std=c++17', '-mavx2', '-ffp-contract=off']
                        flags += ['-O3'] if mode == 'optimized' else [
                            '-O1', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                            '-fno-pie', '-no-pie']
                        if mode == 'forced_fallback':
                            flags += ['-DISAC_NUMERIC_ORIGINAL=1']
                        built = bounded_run(engine, [driver, *flags, str(src), '-lm', '-o', str(exe)],
                                            cwd=root, timeout=60, memory_limit=None)
                        assert built.returncode == 0, built.stderr
                        for variant in kernel['plan']['variants']:
                            vi = {'N1': 1, 'N4': 2, 'MVV': 3}[variant]
                            for index in ([vi, 4] if variant == 'MVV' else [vi]):
                                geometries = [(n, 7, offset) for n in (1, 3, 8, 33, 65) for offset in (0, 1)]
                                if mode == 'optimized':
                                    geometries += [(4096, count, 1)]
                                for n, batch, offset in geometries:
                                    # A prepacked core has no scalar fallback;
                                    # preparation requires a full aligned block.
                                    if index == 4 and n < 17:
                                        continue
                                    run = bounded_run(engine, [str(exe), str(n), str(batch), str(index), 'verify', str(offset)],
                                                      cwd=root, timeout=30, memory_limit=None)
                                    check = dict(compiler=compiler, mode=mode, variant=variant,
                                                 core_only=index == 4, n=n, batch_count=batch,
                                                 offset=offset, correct=run.returncode == 0,
                                                 stdout=run.stdout, stderr=run.stderr[-2000:])
                                    record['checks'].append(check)
                                    assert run.returncode == 0, (key, check)
                previous[sha] = record
            (artifact / 'report.json').write_text(json.dumps(record, indent=2))
            records.append(record)
            print(json.dumps(dict(key=key, checks=len(record['checks']),
                                  reused_from=record.get('reused_identical_harness_from'))), flush=True)
    summary = dict(source_count=len({r['id'] for r in records}), block_count=len(records),
                   unique_harnesses=len(previous), new_timings=False,
                   unique_checks=sum(len(r['checks']) for r in previous.values()), records=records)
    (output / 'summary.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != 'records'}), flush=True)


if __name__ == '__main__':
    main()
