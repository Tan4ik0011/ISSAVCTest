"""Construct/freeze source population, without importing the new recognizer.

Run once after rule-freeze.json, before evaluating any held-out implementation.
Re-running refuses to overwrite the original assessment population.
"""
from pathlib import Path
import datetime,hashlib,json,re
ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/'eval/gramschmidt_coverage'
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
    if (DEST/'manifest.json').exists(): raise RuntimeError('assessment population already frozen')
    freeze=json.loads((DEST/'rule-freeze.json').read_text())
    for path,value in freeze['files'].items():
        if digest(ROOT/path)!=value: raise RuntimeError('rule changed before dataset freeze: '+path)
    original=ROOT/'eval/real_row_corpus/upstream/polybench/linear-algebra/solvers/gramschmidt/gramschmidt.c'
    base=original.read_text();records=[]
    def add(name,text,category,origin,independent=False,expected=True):
        path=DEST/(name+'.c');path.write_text(text,encoding='utf-8',newline='\n')
        records.append({'id':name,'path':path.relative_to(ROOT).as_posix(),'sha256':digest(path),'category':category,
            'origin':origin,'independent_of_development_fixtures':independent,'expected_legal':expected})
    records.append({'id':'polybench_original','path':original.relative_to(ROOT).as_posix(),'sha256':digest(original),
        'category':'real_original','origin':'PolyBench/C 4.2.1-beta10, existing pinned corpus','independent_of_development_fixtures':False,'expected_legal':True})
    names={'A':'storage','R':'factor','Q':'unit','i':'sample','j':'later','k':'pivot','nrm':'energy','m':'height','n':'width',
        '_PB_M':'height','_PB_N':'width','kernel_gramschmidt':'factorize'}
    renamed=re.sub(r'\b('+'|'.join(names)+r')\b',lambda m:names[m[0]],base)
    add('polybench_renamed',renamed,'syntactic_variation','PolyBench original: identifiers and explicit runtime bounds')
    bounds=base.replace('DATA_TYPE nrm;','DATA_TYPE nrm; const int end_height=m+0, end_width=n-0;')
    bounds=bounds.replace('i < _PB_M','i < end_height').replace('k < _PB_N','k < end_width').replace('j < _PB_N','j < end_width')
    add('polybench_bounds',bounds,'syntactic_variation','PolyBench original: immutable local integer aliases')
    equivalent=base.replace('nrm += A[i][k] * A[i][k];','nrm = A[i+0][k] * A[i][k+0] + nrm;')
    equivalent=equivalent.replace('R[k][j] = SCALAR_VAL(0.0);','DATA_TYPE projection=SCALAR_VAL(0.0);')
    equivalent=equivalent.replace('R[k][j] += Q[i][k] * A[i][j];','projection += A[i][j] * Q[i][k];\n          R[k][j]=projection;')
    equivalent=equivalent.replace('A[i][j] = A[i][j] - Q[i][k] * R[k][j];','A[i+0][j] -= R[k][j+0] * Q[i][k];')
    add('polybench_equivalent',equivalent,'syntactic_variation','PolyBench original: local dot and equivalent operations/indices')
    begin=base.index('static\nvoid kernel_gramschmidt');end=base.index('\nint main',begin)
    flat='#include <math.h>\n#include <polybench.h>\n#include "gramschmidt.h"\n'+base[begin:end]
    flat=re.sub(r'DATA_TYPE POLYBENCH_2D\((A|R|Q),[^)]*\)',r'DATA_TYPE *\1',flat)
    flat=flat.replace('DATA_TYPE *Q)','DATA_TYPE *Q, int leading_dimension)')
    flat=re.sub(r'\b(A|R|Q)\[([^]]+)\]\[([^]]+)\]',r'\1[(\2)*leading_dimension+(\3)]',flat)
    add('polybench_flat_adapter',flat,'manual_adaptation','PolyBench function: manually flattened, explicit common row pitch')
    for name in ('independent_2d','independent_flat'):
        path=DEST/(name+'.c')
        records.append({'id':name,'path':path.relative_to(ROOT).as_posix(),'sha256':digest(path),'category':'independent_synthetic',
            'origin':'own full implementation from phase contract after rule freeze; same author, not author-blinded',
            'independent_of_development_fixtures':True,'expected_legal':True})
    for name,before,after in [
        ('reject_wrong_dependency','Q[i][k] * R[k][j]','Q[i][k] * R[j][k]'),
        ('reject_side_effect','nrm += A[i][k] * A[i][k];','nrm += A[i][k] * A[i][k]; puts("effect");'),
        ('reject_mutable_bound','R[k][j] = SCALAR_VAL(0.0);','n--; R[k][j] = SCALAR_VAL(0.0);'),
        ('reject_out_of_bounds','A[i][j];','A[i][j+1];')]:
        add(name,base.replace(before,after),'negative_mutation','PolyBench mutation; not an independent implementation',expected=False)
    path=DEST/'trilinos_original.hpp'
    records.append({'id':'trilinos_original','path':path.relative_to(ROOT).as_posix(),'sha256':digest(path),'category':'real_original',
        'origin':'https://github.com/trilinos/Trilinos/blob/trilinos-release-17-0-0/packages/thyra/core/example/operator_vector/sillyModifiedGramSchmidt.hpp',
        'independent_of_development_fixtures':True,'expected_legal':False,'limitation':'C++ templates, multivector calls and in-place Q, outside C99 three-matrix class'})
    protocol=json.loads((ROOT/'eval/gramschmidt_protocol.json').read_text())
    protocol['benchmarks']=[[200,240,0],[128,96,1]]
    protocol['profiles'][0]='native PolyBench init_array where unchanged; otherwise owned equivalent PolyBench input family'
    protocol['assessment_version']='semantic-coverage-v1'
    pp=DEST/'protocol.json';pp.write_text(json.dumps(protocol,indent=2)+'\n',encoding='utf-8')
    manifest={'schema_version':1,'frozen_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rule_freeze_sha256':digest(DEST/'rule-freeze.json'),
        'protocol_sha256':digest(pp),'records':records,'counting':'source records distinct from independent implementations, builds, numeric cases, timing configurations',
        'rule_changes_after_assessment':[],'evaluation_code_freeze':{p:digest(ROOT/p) for p in ['Backend/gramschmidt_ast.py','Backend/checked_gramschmidt.py','Backend/gramschmidt_runner.py']}}
    (DEST/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'sources':len(records),'categories':{c:sum(r['category']==c for r in records) for c in sorted({r['category'] for r in records})}}))
if __name__=='__main__':main()
