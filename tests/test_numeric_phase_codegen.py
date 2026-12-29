from pathlib import Path
import shutil
import subprocess
import pytest
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_phase_codegen import prepare_phase,generate_phase_candidate,PhaseRejected


def plans(tmp_path,source,language='c'):
    path=tmp_path/('original.c' if language=='c' else 'original.cpp');path.write_text(source)
    result=discover_kernel_patterns(path,CompilationContext(('-x',language,'-std=c99' if language=='c' else '-std=c++17'),str(tmp_path)))
    assert not result['errors']
    return [prepare_phase(p,source) for p in result['patterns']]


@pytest.mark.skipif(not shutil.which('gcc'),reason='native toolchain required')
@pytest.mark.parametrize('variant',['N1','N4','MVV'])
@pytest.mark.parametrize('language',['c','c++'])
def test_update_alias_guards_tails_seeds_and_user_identifiers(tmp_path,variant,language):
    source='''#include <stdio.h>
void f(double*Plo,double*Pb,int n,double Pi){int Pindex;
 if(n) for(Pindex=1;Pindex<n;Pindex++)Plo[Pindex]+=Pi*Pb[Pindex]; else return;
 printf("Pi: %d\\n",Pindex);
}
int main(void){double a[90],b[90];for(int n=0;n<66;n++){
 for(int q=0;q<90;q++){a[q]=q*.25;b[q]=q*.125;}
 f(a+1,b+1,n,.5);
 for(int q=0;q<90;q++)printf("%.12g ",a[q]);puts("");
 f(a,a,n,.5);f(a+1,a,n,.5);
 for(int q=0;q<90;q++)printf("%.12g ",a[q]);puts("");}return 0;}
'''
    # Other initialization loops have integer-derived expressions and cannot
    # masquerade as independent FP memory-update candidates.
    ps=plans(tmp_path,source,language)
    assert len(ps)==1
    candidate=generate_phase_candidate(source,ps,variant).decode()
    assert 'printf("Pi: %d\\n",Pindex);' in candidate
    outputs=[]
    for label,body in [('original',source),('candidate',candidate),('fallback',candidate)]:
        path=tmp_path/(label+('.c' if language=='c' else '.cpp'));path.write_text(body)
        exe=tmp_path/label
        cmd=['gcc' if language=='c' else 'g++','-std=c99' if language=='c' else '-std=c++17','-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)]
        if label=='fallback':cmd.insert(1,'-DISAC_NUMERIC_ORIGINAL=1')
        built=subprocess.run(cmd,capture_output=True,text=True);assert built.returncode==0,built.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True);assert run.returncode==0,run.stderr
        outputs.append(run.stdout)
    assert outputs[0]==outputs[1]==outputs[2]


@pytest.mark.skipif(not shutil.which('gcc'),reason='native toolchain required')
@pytest.mark.parametrize('variant',['N1','N4','MVV'])
@pytest.mark.parametrize('dtype',['double','float'])
def test_multiple_moments_variance_and_nonzero_seed_are_numerically_equivalent(tmp_path,variant,dtype):
    source='''#include <stdio.h>
void f(double*x,double*y,int n){double sx=1,sy=2,sxy=3,sxx=4;
 for(int i=0;i<n;i++){sx+=x[i];sy+=y[i];sxy+=x[i]*y[i];sxx+=x[i]*x[i];}
 double variance=0,mean=1;for(int i=0;i<n;i++){double t=x[i]-mean;variance+=t*t;}
 printf("%.12g %.12g %.12g %.12g %.12g\\n",sx,sy,sxy,sxx,variance);}
int main(void){double x[90],y[90];for(int q=0;q<90;q++){x[q]=q*.125;y[q]=q*.25;}
 for(int n=0;n<66;n++)f(x+1,y+1,n);return 0;}
'''
    source=source.replace('double',dtype).replace('q*.125','q*0.125f' if dtype=='float' else 'q*.125').replace('q*.25','q*0.25f' if dtype=='float' else 'q*.25')
    ps=plans(tmp_path,source);assert len(ps)==2
    outputs=[]
    for label,body in [('original',source),('candidate',generate_phase_candidate(source,ps,variant).decode())]:
        path=tmp_path/(label+'.c');path.write_text(body);exe=tmp_path/label
        built=subprocess.run(['gcc','-std=c99','-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)],capture_output=True,text=True)
        assert built.returncode==0,built.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True);assert run.returncode==0,run.stderr
        outputs.append(run.stdout)
    assert outputs[0]==outputs[1]


@pytest.mark.skipif(not shutil.which('g++'),reason='native toolchain required')
@pytest.mark.parametrize('variant',['N1','N4'])
def test_diagonal_nan_is_not_evaluated_and_column_gathers_preserve_outer_order(tmp_path,variant):
    source='''#include <vector>
#include <cstdio>
#include <cmath>
#include <cfenv>
void f(std::vector<std::vector<double>>&a,std::vector<double>&x,int n){
 for(int i=0;i<n;i++){double sum=2;
 for(int j=0;j<n;j++){if(j!=i)sum+=a[j][i]*x[j];}
 x[i]=sum*.001;}}
int main(){for(int n=1;n<35;n++){std::vector<std::vector<double>>a(n,std::vector<double>(n,.125));std::vector<double>x(n,1);
 for(int i=0;i<n;i++)a[i][i]=NAN;
 std::feclearexcept(FE_ALL_EXCEPT);f(a,x,n);
 for(auto v:x)std::printf("%.12g ",v);std::printf("%d\\n",std::fetestexcept(FE_INVALID));}return 0;}
'''
    ps=plans(tmp_path,source,'c++');assert len(ps)==1
    outputs=[]
    for label,body in [('original',source),('candidate',generate_phase_candidate(source,ps,variant).decode())]:
        path=tmp_path/(label+'.cpp');path.write_text(body);exe=tmp_path/label
        built=subprocess.run(['g++','-std=c++17','-O1','-mavx2','-ffp-contract=off','-fsanitize=address,undefined','-fno-pie','-no-pie',str(path),'-o',str(exe)],capture_output=True,text=True)
        assert built.returncode==0,built.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True);assert run.returncode==0,run.stderr
        outputs.append(run.stdout)
    from Backend.numeric_harness import compare_numeric_console_line
    assert len(outputs[0].splitlines())==len(outputs[1].splitlines())
    assert all(line.split()[-1]=='0' for line in outputs[1].splitlines())
    assert all(a==b or compare_numeric_console_line(a,b) for a,b in zip(outputs[0].splitlines(),outputs[1].splitlines()))


def test_mixed_precision_and_escaped_reduction_are_refused(tmp_path):
    for source in ['double f(float*x,int n){double s=0;for(int i=0;i<n;i++)s+=x[i]*x[i];return s;}',
                   'void f(double*x,int n,double&s){for(int i=0;i<n;i++)s+=x[i]*x[i];}',
                   'double f(double*x,int n){double s=0;double*p=&s;for(int i=0;i<n;i++)s+=x[i]*x[i];return *p;}']:
        with pytest.raises(PhaseRejected):plans(tmp_path,source,'c++' if '&s' in source else 'c')


@pytest.mark.parametrize('variant',['N1','N4','MVV'])
def test_ordered_mode_preserves_cancellation_and_printed_fp64_result(tmp_path,variant):
    source='''#include <stdio.h>
double f(double*x,double*y,int n){double s=0;for(int i=0;i<n;i++)s+=x[i]*y[i];return s;}
int main(void){double x[64],y[64];for(int i=0;i<64;i++){y[i]=1;switch(i%4){case 0:x[i]=1e20;break;case 1:x[i]=1;break;case 2:x[i]=-1e20;break;default:x[i]=3;}}
 for(int n=0;n<=64;n++)printf("%.17g\\n",f(x,y,n));return 0;}
'''
    ps=plans(tmp_path,source);assert len(ps)==1
    ps[0]['ordered_reduction']=True
    outputs=[]
    for label,body in [('original',source),('candidate',generate_phase_candidate(source,ps,variant).decode())]:
        path=tmp_path/(label+'.c');path.write_text(body);exe=tmp_path/label
        run=subprocess.run(['gcc','-std=c99','-O3','-mavx2','-ffp-contract=off',str(path),'-o',str(exe)],capture_output=True,text=True)
        assert run.returncode==0,run.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True);assert run.returncode==0,run.stderr
        outputs.append(run.stdout)
    assert outputs[0]==outputs[1]


@pytest.mark.parametrize('variant',['N1','N4','MVV'])
def test_subtractive_update_preserves_negative_zero_bits(tmp_path,variant):
    source='''#include <stdio.h>
void f(double*a,double*b,int n){for(int i=0;i<n;i++)a[i]-=0.5*b[i];}
int main(void){double a[40],b[40];for(int i=0;i<40;i++){a[i]=-0.0;b[i]=0.0;}f(a,b,40);for(int i=0;i<40;i++)printf("%a\\n",a[i]);return 0;}
'''
    ps=plans(tmp_path,source);assert len(ps)==1
    outputs=[]
    for label,body in [('original',source),('candidate',generate_phase_candidate(source,ps,variant).decode())]:
        path=tmp_path/(label+'.c');path.write_text(body);exe=tmp_path/label
        run=subprocess.run(['gcc','-std=c99','-O3','-mavx2','-ffp-contract=off',str(path),'-o',str(exe)],capture_output=True,text=True)
        assert run.returncode==0,run.stderr
        run=subprocess.run([str(exe)],capture_output=True,text=True);assert run.returncode==0,run.stderr
        outputs.append(run.stdout)
    assert outputs[0]==outputs[1]
