"""Development tests, deliberately separate from the frozen evaluation set."""
import re
import pytest
from Backend.checked_gramschmidt import REFERENCE,GSContext,analyze_gramschmidt,discover_gramschmidt_plan,build_gramschmidt_candidate
from Backend.checked_transformations import PlanRejected

SOURCE=REFERENCE.read_text()

def renamed():
    names={'kernel_gramschmidt':'decompose','A':'work','R':'triangular','Q':'basis','m':'height','n':'width','i':'row','j':'col','k':'pivot','nrm':'length_squared','_PB_M':'height','_PB_N':'width'}
    return re.sub(r'\b('+ '|'.join(names)+r')\b',lambda m:names[m[0]],SOURCE)

@pytest.mark.parametrize('dtype',['double','float'])
@pytest.mark.parametrize('version',['rename','equivalent','local_bounds','local_dot','flat'])
def test_development_supported_class(dtype,version):
    s=renamed()
    if version=='equivalent':
        s=s.replace('length_squared += work[row][pivot] * work[row][pivot];','length_squared = work[row][pivot+0] * work[row][pivot] + length_squared;')
        s=s.replace('work[row][col] = work[row][col] - basis[row][pivot] * triangular[pivot][col];','work[row+0][col] -= triangular[pivot][col+0] * basis[row][pivot];')
        s=s.replace('pivot < width','pivot <= width - 1').replace('pivot++','pivot+=1')
    elif version=='local_bounds':
        s=s.replace('DATA_TYPE length_squared;', 'DATA_TYPE length_squared; const int end_rows=height+0; const int end_cols=width-0;')
        # Only kernel loop bounds, not main / init_array.
        begin=s.index('void decompose');end=s.index('\nint main',begin)
        region=s[begin:end].replace('row < height','row < end_rows').replace('pivot < width','pivot < end_cols').replace('col < width','col < end_cols')
        s=s[:begin]+region+s[end:]
    elif version=='local_dot':
        s=s.replace('triangular[pivot][col] = SCALAR_VAL(0.0);','DATA_TYPE projection=SCALAR_VAL(0.0);')
        s=s.replace('triangular[pivot][col] += basis[row][pivot] * work[row][col];','projection += work[row][col] * basis[row][pivot];\n          triangular[pivot][col]=projection;')
    elif version=='flat':
        # Small own fixture extracted for development, not a real original.
        begin=s.index('static\nvoid decompose');end=s.index('\nint main',begin)
        s='#include <math.h>\n#include <polybench.h>\n#include "gramschmidt.h"\n'+s[begin:end]
        s=re.sub(r'DATA_TYPE POLYBENCH_2D\((work|triangular|basis),[^)]*\)',r'DATA_TYPE *\1',s)
        s=s.replace('DATA_TYPE *basis)','DATA_TYPE *basis, int pitch)')
        s=re.sub(r'\b(work|triangular|basis)\[([^]]+)\]\[([^]]+)\]',r'\1[(\3)+pitch*(\2)+0]',s)
    ctx=GSContext(dtype,32,33,3);shape=analyze_gramschmidt(s,ctx)
    assert shape.function.spelling=='decompose'
    assert shape.matrices=={'A':'work','R':'triangular','Q':'basis'}
    assert shape.layout==('flat' if version=='flat' else '2d')
    plan=discover_gramschmidt_plan(s,ctx);out=build_gramschmidt_candidate(s,plan,ctx)
    assert s.encode()[plan.loop_offset:plan.end_offset].decode() in out
    assert 'void decompose' in out

@pytest.mark.parametrize('before,after,reason',[
    ('DATA_TYPE nrm;','int nrm;','type'),
    ('nrm += A[i][k] * A[i][k];','nrm += A[i][k] * A[i][k]; puts("effect");','effects'),
    ('int i, j, k;','int i, j, k; int end=n;','bounds'),
    ('A[i][j] = A[i][j] - Q[i][k] * R[k][j];','A[i][j] = A[i][j] - Q[i][k] * R[j][k];','index'),
])
def test_reject_unproved_semantics(before,after,reason):
    s=SOURCE.replace(before,after)
    if reason=='bounds': s=s.replace('j < _PB_N','j < end').replace('R[k][j] = SCALAR_VAL(0.0);','end=n; R[k][j] = SCALAR_VAL(0.0);')
    with pytest.raises(PlanRejected): discover_gramschmidt_plan(s)
