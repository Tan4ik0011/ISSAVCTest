"""The complete-procedure verifier must detect broken matrix transformations."""
import os
from pathlib import Path
import shutil
import pytest
from Backend.benchmarker import BenchmarkEngine
from Backend.householder_eval import build_householder_source
from Backend.leading_vectors_runner import FLAGS


@pytest.mark.skipif(not shutil.which('g++'),reason='GCC required; executed in benchmark runner')
@pytest.mark.parametrize('damage',['left','right','q'])
def test_procedure_invariants_reject_corrupted_phases(tmp_path,damage):
    source=build_householder_source(9)
    if damage=='left': source=source.replace('a[i*lda+j]-=2*v[i]*sum','a[i*lda+j]+=2*v[i]*sum')
    elif damage=='right': source=source.replace('right(a,v.data(),n,lda,start,n,2.0);',';')
    else: source=source.replace('right(q,v.data(),n,lda,start,n,2.0);',';')
    uid=int(os.environ['BENCHMARK_SANDBOX_UID']) if 'BENCHMARK_SANDBOX_UID' in os.environ else None
    engine=BenchmarkEngine(sandbox_uid=uid,sandbox_gid=uid)
    if uid is not None and os.name=='posix':
        os.chown(tmp_path,uid,uid)
        # Pytest's root-owned parents need traversal, but not write access.
        for parent in tmp_path.parents:
            if str(parent)=='/tmp': break
            parent.chmod(parent.stat().st_mode|0o111)
    src=tmp_path/'broken.cpp';src.write_text(source,encoding='utf-8')
    exe=tmp_path/'broken'
    compiled=engine._run_process(['g++',*FLAGS,str(src),'-o',str(exe)],cwd=tmp_path,timeout=60,memory_limit=1024*1024*1024,cpu_limit=60)
    assert compiled.returncode==0,compiled.stderr
    result=engine._run_process([str(exe)],cwd=tmp_path,timeout=30,memory_limit=1024*1024*1024,cpu_limit=30)
    assert result.returncode==2 and 'invariant failure' in result.stderr
