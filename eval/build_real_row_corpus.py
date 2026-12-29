"""Freeze expert labels before retrieval and measurements; originals != adapters."""
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from time import perf_counter
from Backend.checked_leading_vectors import discover_leading_vectors_plans
from Backend.checked_transformations import PlanRejected

ROOT=Path(__file__).resolve().parent/'real_row_corpus'
MATCH='computational_match'
NO='not_fit'

# Inclusive lines in verbatim release files. Target is row dot + same-vector update,
# including transposed/implicit-vector branches that require manual adaptation.
LABELS=(
 ('lapack_dlarf_right','lapack','SRC/dlarf.f',205,220,MATCH,'Dense real right reflector; Fortran, BLAS calls, column-major and INCV prevent direct lowering.'),
 ('lapack_slarf_right','lapack','SRC/slarf.f',205,220,MATCH,'FP32 counterpart; same dense right operation and unsupported representation.'),
 ('lapack_dlarf_left','lapack','SRC/dlarf.f',189,204,MATCH,'Same dot/update on transposed storage; left backend and conversion costs must be separate.'),
 ('lapack_slarf_left','lapack','SRC/slarf.f',189,204,MATCH,'FP32 transposed left counterpart; annotated to cover every qualifying branch in the supplied file.'),
 ('lapack_dgehd2_right','lapack','SRC/dgehd2.f',202,205,MATCH,'DLARF1F right call inside a Hessenberg procedure; implicit first entry, inter-phase dependencies, aliasing and context need proofs.'),
 ('lapack_dgehd2_left','lapack','SRC/dgehd2.f',207,210,MATCH,'DLARF1F left call requires transposed support and proof of context; mathematical match only.'),
 ('lapack_dlarfg','lapack','SRC/dlarfg.f',139,189,NO,'Builds a reflector using norms, scaling and branches; no row dot/update pair.'),
 ('eigen_householder_right','eigen','Eigen/src/Householder/Householder.h',151,172,MATCH,'Real specialization of C -= tau*(C*v)*v^T; v[0]=1, expression templates and workspace.'),
 ('eigen_householder_left','eigen','Eigen/src/Householder/Householder.h',113,134,MATCH,'Left operation matches after transposition; production row layout does not directly support it.'),
 ('eigen_hessenberg_right','eigen','Eigen/src/Eigenvalues/HessenbergDecomposition.h',316,318,MATCH,'Right call in dependent outer decomposition; complex conjugation excluded from real pilot.'),
 ('eigen_hessenberg_left','eigen','Eigen/src/Eigenvalues/HessenbergDecomposition.h',312,314,MATCH,'Left call in dependent outer decomposition; transpose and context proofs required.'),
 ('poly_gramschmidt_projection','polybench','linear-algebra/solvers/gramschmidt/gramschmidt.c',96,103,MATCH,'For fixed k, each remaining column has dot/update with Q[:,k]. Transposed adapter represents A update only; R output and full QR omitted.'),
 ('poly_gemver','polybench','linear-algebra/blas/gemver/gemver.c',95,112,NO,'Rank-two addition and matrix/vector products use different vectors; no same-vector dot-dependent matrix update.'),
 ('poly_gesummv','polybench','linear-algebra/blas/gesummv/gesummv.c',81,97,NO,'Two matrix/vector reductions with vector outputs; no matrix update.'),
 ('poly_atax','polybench','linear-algebra/kernels/atax/atax.c',75,91,NO,'A^T*(A*x) writes output vectors; matrix remains unchanged.'),
 ('poly_bicg','polybench','linear-algebra/kernels/bicg/bicg.c',84,96,NO,'Two reductions into vectors; matrix is not updated.'),
 ('poly_gemm','polybench','linear-algebra/blas/gemm/gemm.c',86,98,NO,'Matrix/matrix product has per-column operands, not a shared-vector row reflector.'),
 ('poly_durbin','polybench','linear-algebra/solvers/durbin/durbin.c',70,98,NO,'Toeplitz recurrence with ordered updates; not independent row dot/update.'),
 ('poly_jacobi','polybench','stencils/jacobi-1d/jacobi-1d.c',74,82,NO,'Neighbour stencil and time dependence; unrelated to the target operation.'),
)

ADAPTERS={
 'lapack_right_double':('double','lapack_dlarf_right',
     'Dense real right branch, INCV=1; matrix repacked column-major -> row-major. BLAS calls scalarized; zero-tail trimming omitted; workspace eliminated. Packaging/copy/BLAS costs excluded.',
     '''void lapack_right_double(double* c, const double* v, int rows, int lda, int start, int n, double tau) {
    for (int r = 0; r < rows; ++r) {
        double work = 0.0;
        for (int j = start; j < n; ++j) { work += c[r * lda + j] * v[j]; }
        work *= tau;
        for (int j = start; j < n; ++j) { c[r * lda + j] -= work * v[j]; }
    }
}
'''),
 'lapack_right_float':('float','lapack_slarf_right',
     'Same manual layout/BLAS adaptation for SLARF, real FP32 and INCV=1; conversion and workspace costs excluded.',
     '''void lapack_right_float(float* c, const float* v, int rows, int lda, int start, int n, float tau) {
    for (int r = 0; r < rows; ++r) {
        float work = 0.0f;
        for (int j = start; j < n; ++j) { work += c[r * lda + j] * v[j]; }
        work *= tau;
        for (int j = start; j < n; ++j) { c[r * lda + j] -= work * v[j]; }
    }
}
'''),
 'eigen_right_double':('double','eigen_householder_right',
     'Real specialization, essential vector materialized with v[start]=1. Eigen expressions and workspace replaced by scalar row passes; only prepared buffers timed. Complex specialization excluded.',
     '''void eigen_right_double(double* matrix, const double* vector, int count, int pitch, int first, int end, double coefficient) {
    for (int row = 0; row < count; ++row) {
        double* data = matrix + row * pitch;
        double sum = 0.0;
        for (int j = first; j < end; ++j) { sum = sum + vector[j] * data[j]; }
        sum = coefficient * sum;
        for (int j = first; j < end; ++j) { data[j] = data[j] - vector[j] * sum; }
    }
}
'''),
 'poly_projection_double':('double','poly_gramschmidt_projection',
     'Fixed k and remaining columns only; transposed A stored as rows, Q[:,k] copied to independent vector. Coefficient must be 1 in the original projection. R[k,j] observable output is NOT represented; full QR and repacking are excluded.',
     '''void poly_projection_double(double* transposed, const double* q_column, int columns, int ld, int begin, int end, double coefficient) {
    for (int col = 0; col < columns; ++col) {
        double sum = 0.0;
        for (int i = begin; i < end; ++i) { sum += q_column[i] * transposed[col * ld + i]; }
        sum *= coefficient;
        for (int i = begin; i < end; ++i) { transposed[col * ld + i] -= q_column[i] * sum; }
    }
}
'''),
}

def digest(data): return hashlib.sha256(data).hexdigest()

def ast_check(source):
    start=perf_counter()
    try:
        plans=discover_leading_vectors_plans(source)
        return dict(supported=True,plans=[asdict(p) for p in plans],seconds=perf_counter()-start)
    except PlanRejected as exc:
        return dict(supported=False,reason_code=exc.code,reason=str(exc),seconds=perf_counter()-start)

def build(root=ROOT):
    sources=json.loads((root/'sources.json').read_text())
    known={f['path']:f for package in sources['packages'] for f in package['files']}
    cases=[];local=[]
    for ident,project,relative,first,last,label,reason in LABELS:
        path=f'upstream/{project}/{relative}';data=(root/path).read_bytes()
        if digest(data)!=known[path]['sha256']: raise ValueError('changed original: '+path)
        text=data.decode();lines=text.splitlines(keepends=True)
        if not 1<=first<=last<=len(lines): raise ValueError('invalid annotation range')
        detection=ast_check(text)
        detection.pop('seconds') # Stable annotation identity, not a timing artifact.
        if detection['supported']: raise ValueError('update original gold label; newly supported')
        cases.append(dict(id=ident,kind='original',project=project,path=path,source_sha256=digest(data),
            first_line=first,last_line=last,region_sha256=digest(''.join(lines[first-1:last]).encode()),
            label=label,reason=reason,current_ast=detection))
    for name,(precision,parent,changes,code) in ADAPTERS.items():
        parent_case=next(c for c in cases if c['id']==parent)
        note='// Manual research adapter; see corpus labels.json for original, constraints and omitted work.\n'
        path=f'adapters/{name}.cpp';target=root/path;target.parent.mkdir(exist_ok=True)
        code=note+code;target.write_bytes(code.encode())
        detection=ast_check(code)
        detection.pop('seconds')
        if not detection['supported']: raise ValueError('adapter not recognized: '+name)
        cases.append(dict(id=name,kind='adapter',project=parent_case['project'],path=path,source_sha256=digest(code.encode()),
            first_line=2,last_line=len(code.splitlines()),label='supported_now',parent_id=parent,parent_sha256=parent_case['source_sha256'],
            scalar_type=precision,changes=changes,whole_original_equivalence_claimed=False,current_ast=detection))
    for package in sources['packages']:
        if package['project']!='polybench': continue
        for file in package['files']:
            existing=Path(__file__).resolve().parents[1]/'examples/polybench'/file['upstream_path']
            raw=existing.read_bytes();upstream=(root/file['path']).read_bytes()
            if raw.replace(b'\r\n',b'\n')!=upstream: raise ValueError('local PolyBench content differs')
            local.append(dict(path=existing.relative_to(Path(__file__).resolve().parents[1]).as_posix(),raw_sha256=digest(raw),
                canonical_lf_sha256=digest(raw.replace(b'\r\n',b'\n')),upstream_sha256=file['sha256'],difference='CRLF vs LF only' if raw!=upstream else 'none'))
    artifact=dict(schema_version=2,scope='same-vector dot plus dot-dependent matrix update; not general SIMD suitability',
        annotation_history='v1 omitted SLARF left and both decomposition left calls; v1 archived before correction after exploratory pilot. v2 is frozen before the second strict-schema pilot; this is not an untouched blind annotation study.',
        labels='supported_now / computational_match / not_fit',cases=cases,local_polybench=local,
        originals_count=sum(c['kind']=='original' for c in cases),adapters_count=sum(c['kind']=='adapter' for c in cases),
        leakage_policy='labels frozen before model calls; model receives source text and task only, never labels or adapter links')
    encoded=json.dumps(artifact,sort_keys=True,ensure_ascii=True,indent=2).encode()
    (root/'labels.json').write_bytes(encoded);(root/'labels.sha256').write_text(digest(encoded)+'\n')
    lines=['# Небольшой корпус реального кода','',
           'Оригиналы LAPACK 3.12.1, Eigen 3.4.0, PolyBench/C 4.2.1-beta сохранены побайтово с лицензиями и хешами. Все десять выбранных PolyBench-файлов совпали с уже имеющимися examples/polybench после CRLF→LF.',
           '', 'Разметка относится к dot/update с одним общим вектором. «Не подходит» не означает невозможность иных SIMD-преобразований.',
           '', '| Объект | Вид | Строки | Разметка | Почему |','|---|---|---|---|---|']
    for c in cases:
        lines.append(f"| {c['id']} | {c['kind']} | {c['first_line']}–{c['last_line']} | {c['label']} | {c.get('reason',c.get('changes'))} |")
    lines += ['', 'Оригиналы и адаптации имеют разные знаменатели покрытия. Никакой адаптер не заявлен как эквивалентная замена полной оригинальной функции. Стоимость упаковки, построения отражения, workspace, BLAS и пропущенные результаты указаны отдельно. Готовые буферы адаптера нельзя использовать для вывода об ускорении LAPACK/Eigen/полного QR.',
              '', 'Происхождение: [LAPACK](https://github.com/Reference-LAPACK/lapack/tree/v3.12.1), [Eigen](https://gitlab.com/libeigen/eigen/-/tree/3.4.0), [PolyBench авторов](https://sourceforge.net/projects/polybench/files/).',
              '', 'sources.json связывает версии, архивы, лицензии и файлы; labels.json содержит точные диапазоны и SHA-256. Источник служебного DLARF1F также сохранён: именно его вызывает DGEHD2 этой версии.', '']
    (root/'README.md').write_text('\n'.join(lines),encoding='utf-8')
    return artifact

if __name__=='__main__':
    report=build();print(json.dumps(dict(originals=report['originals_count'],adapters=report['adapters_count'],labels=dict(Counter(c['label'] for c in report['cases'])))))
