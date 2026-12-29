from pathlib import Path
import pytest
from Backend.numeric_discovery import CompilationContext
from Backend.numeric_kernel_patterns import discover_kernel_patterns, selected_function_scope


def inspect(tmp_path, body, language='c', prefix=''):
    path = tmp_path/('input.c' if language == 'c' else 'input.cpp')
    path.write_text(prefix + body)
    context = CompilationContext(('-x', language, '-std=c99' if language == 'c' else '-std=c++17'), str(tmp_path))
    result = discover_kernel_patterns(path, context)
    assert not result['errors'], result
    return result['patterns']


@pytest.mark.parametrize('assignment', ['sum += a[k]*x[k]', 'sum = sum + a[k]*x[k]', 'sum -= a[k]*x[k]'])
def test_embedded_dot_preserves_scalar_seed_and_outer_context(tmp_path, assignment):
    patterns = inspect(tmp_path, f'''double f(double *a,double *x,int n) {{
      double sum=3.5; if(n==0)return sum;
      for(int k=2;k<n;++k){{{assignment};}}
      return sum/2;
    }}''')
    assert len(patterns) == 1 and patterns[0]['family'] == 'dot'
    assert patterns[0]['phases'][0]['seed'] == 'existing destination value at loop entry'
    assert not patterns[0]['rewrite_authorized']


def test_multiple_moments_and_float_variance_temporary(tmp_path):
    patterns = inspect(tmp_path, '''void f(float*x,float*y,int n) {
      float sx=0,sy=0,sxy=0,sxx=0;
      for(int i=0;i<n;i++){sx+=x[i];sy+=y[i];sxy+=x[i]*y[i];sxx+=x[i]*x[i];}
      float variance=0,mean=sx/n;
      for(int i=0;i<n;i++){float t=x[i]-mean;variance+=t*t;}
    }''')
    assert [p['family'] for p in patterns] == ['moments', 'variance']
    assert len(patterns[0]['phases']) == 4
    assert patterns[1]['phases'][0]['scalar_type'] == 'float'


def test_diagonal_exclusion_and_serial_outer_rows(tmp_path):
    patterns = inspect(tmp_path, '''void f(double a[32][32],double*x,int n){
      for(int i=0;i<n;i++){double sum=0;
        for(int j=0;j<n;j++){if(i!=j)sum+=a[i][j]*x[j];}
        x[i]=sum;
      }}''')
    assert len(patterns) == 1 and patterns[0]['preserve_outer_order']
    assert patterns[0]['phases'][0]['masks'][0]['op'] == '!='
    assert 'nested_row_or_column_layout' in patterns[0]['proof_obligations']


def test_update_phase_and_reverse_dot_have_separate_ranges(tmp_path):
    patterns = inspect(tmp_path, '''double f(double a[32][32],double*x,int n,int row,int pivot,double ratio){
      for(int k=1;k<=n;k++)a[row][k]=a[row][k]-ratio*a[pivot][k];
      double s=2;
      for(int j=n-1;j>=0;--j)s+=a[row][j]*x[j];
      return s;
    }''')
    assert [p['family'] for p in patterns] == ['update', 'dot']
    assert patterns[1]['range']['increment'] == '--j'


def test_coupled_backward_index_is_visible_but_requires_proof(tmp_path):
    patterns = inspect(tmp_path, '''double f(double*a,double*x,int n){
      int l=n-1; double s=0;
      for(int j=0;j<n;j++){s=s+a[l]*x[l];l--;}
      return s;
    }''')
    assert len(patterns) == 1
    assert patterns[0]['auxiliary_inductions'] == ['l--']
    assert 'coupled_auxiliary_induction' in patterns[0]['proof_obligations']


def test_real_standard_vector_access_and_separate_projection_phases(tmp_path):
    patterns = inspect(tmp_path, '''void f(std::vector<std::vector<double>>&a,int n,int row,int pivot){
      double s=0;
      for(int k=0;k<n;k++)s+=a[row][k]*a[pivot][k];
      for(int k=0;k<n;k++)a[row][k]-=s*a[pivot][k];
    }''', 'c++', '#include <vector>\n')
    assert [p['family'] for p in patterns] == ['dot', 'update']
    assert patterns[0]['memory_layouts'] == ['std_vector']


@pytest.mark.parametrize('body', [
    'for(int i=0;i<n;i++){sum+=a[i]*x[i];puts("side effect");}',
    'for(int i=0;i<n;i++){if(a[i]>0)sum+=a[i]*x[i];}',
    'for(int i=0;i<n;i++){sum+=sum*a[i];}',
    'for(int i=0;i<n;i++){a[i]=a[i]*x[i];}',
    'for(int i=0;i<n;i++){static double t=1;sum+=a[i]*t;}',
    'for(int i=0;i<n;i++){sum+=unknown(a[i]);}',
])
def test_effects_nonlinear_updates_and_nonadditive_recurrences_are_not_dot_patterns(tmp_path, body):
    assert not inspect(tmp_path, 'int puts(const char*);double unknown(double);double f(double*a,double*x,int n){double sum=0;'+body+'return sum;}')


def test_volatile_and_custom_overloaded_accessors_are_not_standard_memory(tmp_path):
    assert not inspect(tmp_path, 'double f(volatile double*a,int n){double sum=0;for(int i=0;i<n;i++)sum+=a[i]*a[i];return sum;}')
    assert not inspect(tmp_path, 'struct Buffer{double operator[](int);};double f(Buffer&a,int n){double sum=0;for(int i=0;i<n;i++)sum+=a[i]*a[i];return sum;}', 'c++')


def test_scope_excludes_unreachable_helpers_and_keeps_recursive_closure():
    inventory = {'function_records': [{'usr':'main','callees':['helper']},
                  {'usr':'helper','callees':['main']}, {'usr':'unused','callees':[]}]}
    assert selected_function_scope(inventory, {'usr':'main','program_harness':True}) == {'main','helper'}
    assert selected_function_scope(inventory, {'usr':'helper'}) == {'helper'}
