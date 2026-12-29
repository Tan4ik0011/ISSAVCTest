from pathlib import Path
from Backend.structural_audit import audit
from Backend.tsvc_context import contract

SOURCE='void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=a[i]*b[i];}'
UNROLL='void f(float*a,const float*b,int n){int j=0;for(;j<=n-2;j+=2){a[j]=a[j]*b[j];a[j+1]=a[j+1]*b[j+1];}for(;j<n;++j)a[j]=a[j]*b[j];}'


def test_scalar_unrolling_proves_coverage_and_alias_sensitive_store_order():
    result=audit(SOURCE,UNROLL,{'size_parameter':'n','size_domain':'non-negative sizes'})
    assert result['decision']=='accepted' and result['lane_width']==2
    assert not result['formal_proof'] and result['extra_model_calls']==0


def test_wrong_tail_guard_reordered_fp_and_extra_early_return_are_never_approved():
    for wrong in (UNROLL.replace('j<=n-2','j<n'),UNROLL.replace('j<n;++j','j<n-1;++j'),
                  UNROLL.replace('a[j+1]*b[j+1]','a[j+1]+b[j+1]'),
                  UNROLL.replace('for(;j<n','return;for(;j<n')):
        assert audit(SOURCE,wrong)['decision']=='needs_review'


def vector_candidate():
    source=Path('eval/tsvc151/sources/vtv.cpp').read_text()
    start=source.index('for (int i = 0; i < n; i++) {')
    end=source.index('tsvc_observed_scalar',start)
    loop='for(int j=0;j<n;j+=8){__m256 v=_mm256_mul_ps(_mm256_loadu_ps(a+j),_mm256_loadu_ps(b+j));_mm256_storeu_ps(a+j,v);}\n'
    return source,'#include <immintrin.h>\n'+source[:start]+loop+source[end:]


def test_direct_simd_requires_real_pinned_disjoint_domain_and_exact_fp_tree():
    source,candidate=vector_candidate()
    proof=audit(source,candidate,contract(source))
    assert proof['decision']=='accepted' and proof['lane_width']==8
    assert audit(source,candidate.replace('_mm256_mul_ps','_mm256_add_ps'),contract(source))['decision']=='needs_review'
    assert audit(source,candidate.replace('a+j,v','a+j+1,v'),contract(source))['decision']=='needs_review'


def test_vector_access_without_tail_cannot_use_arbitrary_size_or_forged_disjointness():
    simd='#include <immintrin.h>\nvoid f(float*a,const float*b,int n){for(int i=0;i<n;i+=8)_mm256_storeu_ps(a+i,_mm256_mul_ps(_mm256_loadu_ps(a+i),_mm256_loadu_ps(b+i)));}'
    assert audit(SOURCE,simd,{'kind':'tsvc_context'})['decision']=='needs_review'
    assert audit(SOURCE,simd,{'size_parameter':'n'})['decision']=='needs_review'


def test_no_certificate_for_source_dependencies_or_changes_outside_loop():
    source,candidate=vector_candidate()
    assert audit(source,candidate.replace('tsvc_observed_scalar = 0.','tsvc_observed_scalar = a[0]'),contract(source))['decision']=='needs_review'
    recursive=Path('eval/tsvc151/sources/s111.cpp').read_text()
    assert audit(recursive,candidate,contract(recursive))['decision']=='needs_review'
