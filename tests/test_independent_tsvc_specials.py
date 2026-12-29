from pathlib import Path
import hashlib
import shutil
from Backend.benchmarker import BenchmarkEngine,CompilerConfig
from Backend.generated_tsvc import build_wrapper
from Backend.tsvc_context import source_case
from Backend.generated_runner import FLAGS

ROOT=Path(__file__).resolve().parents[1]


def test_independent_nan_detects_unmodified_qwen_wrong_else_branch():
    original=(ROOT/'eval/tsvc151/sources/s441.cpp').read_text(encoding='utf8')
    candidate=(ROOT/'tests/fixtures/tsvc151/s441_model_wrong_nan.cpp').read_text(encoding='utf8')
    assert hashlib.sha256(candidate.encode()).hexdigest()=='4b8b6e55f73c49b15918a94b62c0fef68734a35b95b09717d1d42b6a512eb8fe'
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    wrapper=build_wrapper(original,candidate,source_case(original),engine,independent_specials=True)
    args=[['280','3','101','9','2']] # Only d is NaN; other buffers keep finite LCG values.
    for name,compiler,flags in [('GCC','g++',FLAGS),('ASan','g++',engine.sanitizer_flags[0][1])]:
        row=engine._compile_and_run(wrapper,CompilerConfig(name,compiler,flags),shutil.which(compiler),
            run_arguments=args,run_case_ids=['isolated_nan_d'],measure_performance=False)
        assert row['valid'] is False and row['mismatches']>0


def test_reference_matches_itself_for_each_independent_special_array():
    source=(ROOT/'eval/tsvc151/sources/s441.cpp').read_text(encoding='utf8')
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002)
    wrapper=build_wrapper(source,source,source_case(source),engine,independent_specials=True)
    args=[['280','1','101',str(profile),'2'] for profile in range(6,50)]
    row=engine._compile_and_run(wrapper,CompilerConfig('GCC','g++',FLAGS),shutil.which('g++'),
        run_arguments=args,run_case_ids=[f'isolated_{p}' for p in range(6,50)],measure_performance=False)
    assert row['valid'] and len(row['cases'])==44


def test_default_wrapper_has_no_independent_profile_logic():
    source=(ROOT/'eval/tsvc151/sources/s441.cpp').read_text(encoding='utf8')
    engine=BenchmarkEngine()
    wrapper=build_wrapper(source,source,source_case(source),engine)
    assert 'profile>=6' not in wrapper and 'INDEPENDENT_SPECIALS' not in wrapper
