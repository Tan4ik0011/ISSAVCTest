"""Download release snapshots, preserve bytes and licenses, never extract arbitrary paths."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

PACKAGES=(
    ('lapack','3.12.1','https://github.com/Reference-LAPACK/lapack','https://codeload.github.com/Reference-LAPACK/lapack/tar.gz/refs/tags/v3.12.1',
     ('SRC/dlarf.f','SRC/slarf.f','SRC/dlarf1f.f','SRC/dgehd2.f','SRC/dlarfg.f','LICENSE')),
    ('eigen','3.4.0','https://gitlab.com/libeigen/eigen','https://gitlab.com/libeigen/eigen/-/archive/3.4.0/eigen-3.4.0.tar.gz',
     ('Eigen/src/Householder/Householder.h','Eigen/src/Eigenvalues/HessenbergDecomposition.h','COPYING.MPL2','COPYING.BSD','COPYING.README')),
    ('polybench','4.2.1-beta','https://sourceforge.net/projects/polybench/','https://downloads.sourceforge.net/project/polybench/polybench-c-4.2.1-beta.tar.gz',
     ('linear-algebra/solvers/gramschmidt/gramschmidt.c','linear-algebra/blas/gemver/gemver.c',
      'linear-algebra/blas/gesummv/gesummv.c','linear-algebra/kernels/atax/atax.c','linear-algebra/kernels/bicg/bicg.c',
      'linear-algebra/blas/gemm/gemm.c','linear-algebra/solvers/durbin/durbin.c','stencils/jacobi-1d/jacobi-1d.c','LICENSE.txt','README')),
)

def sha(data): return hashlib.sha256(data).hexdigest()

def acquire(root):
    root=root.resolve(); root.mkdir(parents=True,exist_ok=True)
    packages=[]
    for name,version,homepage,url,wanted in PACKAGES:
        cache=root/'archives'/f'{name}-{version}.tar.gz';cache.parent.mkdir(exist_ok=True)
        if not cache.exists():
            print(f'Fetching {name} {version}',flush=True)
            request=urllib.request.Request(url,headers={'User-Agent':'ISAC-research-corpus/1'})
            with urllib.request.urlopen(request,timeout=60) as response: data=response.read(32*1024*1024+1)
            if len(data)>32*1024*1024: raise ValueError('archive size limit')
            with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive: archive.getmembers()
            cache.write_bytes(data)
        data=cache.read_bytes();files=[]
        with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
            for relative in wanted:
                matches=[m for m in archive.getmembers() if m.isfile() and m.name.split('/',1)[-1]==relative]
                if len(matches)!=1: raise ValueError(f'{name}: exact member missing: {relative}')
                original=archive.extractfile(matches[0]).read()
                target=(root/'upstream'/name/relative).resolve()
                if not target.is_relative_to(root): raise ValueError('path outside corpus')
                target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists() and target.read_bytes()!=original: raise ValueError('existing snapshot differs')
                target.write_bytes(original)
                files.append(dict(path=target.relative_to(root).as_posix(),upstream_path=relative,sha256=sha(original),bytes=len(original)))
        packages.append(dict(project=name,version=version,homepage=homepage,archive_url=url,archive_sha256=sha(data),files=files))
    manifest=dict(schema_version=1,packages=packages,policy='verbatim release files; adaptations stored separately; archive and file hashes are authoritative')
    (root/'sources.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    return manifest

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path('eval/real_row_corpus'));args=p.parse_args()
    report=acquire(args.root);print(json.dumps({x['project']:len(x['files']) for x in report['packages']}))

if __name__=='__main__': main()
