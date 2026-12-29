import pytest
from Backend.numeric_discovery import CompilationContext, discover_numeric_loops
from Backend.numeric_harness import select_harness_function, select_program_harness


def discover(tmp_path, code):
    source = tmp_path / 'original.cpp'
    source.write_text(code)
    return discover_numeric_loops(source, CompilationContext(('-x','c++','-std=c++17'),str(tmp_path)))


def test_main_method_does_not_get_silently_renamed_by_include_harness(tmp_path):
    inv = discover(tmp_path, '''extern "C" int puts(const char*);
struct Speaker { double main(double x) { puts(__func__); return x; } };
void kernel(double*a,int n){for(int i=0;i<n;++i)a[i]=Speaker{}.main(a[i])*0.5;}
int main(){double a[1]={2};kernel(a,1);return 0;}''')
    assert inv['parse_success'] and inv['candidate_count']
    assert inv['include_harness_main_collisions']
    with pytest.raises(ValueError, match='main_identifier_effects_require_linked_harness'):
        select_harness_function(inv, 'c++')
    assert select_program_harness(inv)['program_harness']


def test_actual_global_main_prototype_and_definition_are_allowed(tmp_path):
    inv = discover(tmp_path, '''int main();
void kernel(double*a,int n){for(int i=0;i<n;++i)a[i]*=0.5;}
int main(){return 0;}''')
    assert inv['parse_success'] and not inv['include_harness_main_collisions']
    assert select_harness_function(inv, 'c++')['name'] == 'kernel'


def test_macro_reference_to_main_requires_linked_harness(tmp_path):
    inv = discover(tmp_path, '''#define NAME main
void kernel(double*a,int n){for(int i=0;i<n;++i)a[i]*=0.5;}
int main(){return 0;}''')
    assert inv['parse_success'] and inv['include_harness_main_collisions']
    with pytest.raises(ValueError, match='linked_harness'):
        select_harness_function(inv, 'c++')
