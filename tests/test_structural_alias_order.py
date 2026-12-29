from Backend.structural_audit import audit
import subprocess
from pathlib import Path

DOMAIN={'size_parameter':'n','size_domain':'non-negative sizes'}
SOURCE='void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=b[i]+1.0f;}'
HOIST='void f(float*a,const float*b,int n){int j=0;for(;j<=n-2;j+=2){float ahead=b[j+1];a[j]=b[j]+1.0f;a[j+1]=ahead+1.0f;}for(;j<n;++j)a[j]=b[j]+1.0f;}'


def test_unknown_alias_rejects_load_hoisted_across_a_store():
    proof=audit(SOURCE,HOIST,DOMAIN)
    assert proof['decision']=='needs_review' and 'Read moved' in proof['reason']


def test_alias_counterexample_is_observed_by_native_execution(tmp_path):
    path=tmp_path/'alias.cpp'
    path.write_text(SOURCE.replace('f(','original(')+'\n'+HOIST.replace('f(','candidate(')+'''
int main(){float one[3]={0,3,5},two[3]={0,3,5};original(one+1,one,2);candidate(two+1,two,2);
return one[1]==1&&one[2]==2&&two[1]==1&&two[2]==4?0:1;}
''')
    subprocess.run(['g++','-std=c++17','-O3','-ffp-contract=off',str(path),'-o',str(tmp_path/'test')],check=True)
    subprocess.run([str(tmp_path/'test')],check=True)


def test_same_base_loop_state_is_carried_between_unrolled_iterations():
    source='void f(float*a,int n){for(int i=0;i<n;++i)a[i+1]=a[i]+1.0f;}'
    correct='void f(float*a,int n){int j=0;for(;j<=n-2;j+=2){a[j+1]=a[j]+1.0f;a[j+2]=a[j+1]+1.0f;}for(;j<n;++j)a[j+1]=a[j]+1.0f;}'
    wrong=correct.replace('a[j+1]=a[j]+1.0f;a[j+2]=a[j+1]+1.0f;',
        'float old=a[j+1];a[j+1]=a[j]+1.0f;a[j+2]=old+1.0f;')
    assert audit(source,correct,DOMAIN)['decision']=='accepted'
    assert audit(source,wrong,DOMAIN)['decision']=='needs_review'


def test_unbounded_positive_guard_addition_and_cancelled_overflow_are_rejected():
    candidate=HOIST.replace('float ahead=b[j+1];','').replace('ahead+1.0f','b[j+1]+1.0f')
    assert audit(SOURCE,candidate,DOMAIN)['decision']=='accepted'
    unsafe=candidate.replace('j<=n-2','j+2<=n')
    assert 'overflow' in audit(SOURCE,unsafe,DOMAIN)['reason']
    unsafe=candidate.replace('j<=n-2','j+2147483647<=n+2147483645')
    assert 'overflow' in audit(SOURCE,unsafe,DOMAIN)['reason']


def test_volatile_read_count_is_not_collapsed_into_an_ordinary_epoch():
    source=SOURCE.replace('const float*b','volatile float*b')
    candidate=HOIST.replace('const float*b','volatile float*b')
    proof=audit(source,candidate,DOMAIN)
    assert proof['decision']=='needs_review'
