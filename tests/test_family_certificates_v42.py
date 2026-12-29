from pathlib import Path

import pytest

from Backend.candidate_qualification import transformation_scope
from Backend.structural_audit import audit
from Backend.tsvc_context import contract

DOMAIN = {"size_parameter": "n", "size_domain": "non-negative sizes"}


def test_fission_preserves_per_element_fp_state_on_a_single_allocation():
    source = """void f(float*a,int n){for(int i=0;i<n;++i){
        a[i]+=1.0f;a[i]*=2.0f;}}"""
    candidate = """void f(float*a,int n){
        for(int j=0;j<n;++j)a[j]+=1.0f;
        for(int k=0;k<n;++k)a[k]*=2.0f;}"""
    proof = audit(source, candidate, DOMAIN)
    assert proof["decision"] == "accepted"
    assert proof["family"] == "pointwise_fission"
    assert proof["policy"] == "scalar_family_trace_v42"
    from Backend.numerical_contract import contract as numeric_contract
    assert proof["numerical_contract_sha256"] == numeric_contract("strict")["sha256"]
    assert not proof["formal_proof"]
    assert transformation_scope(source, candidate) == "changed_loop_code"


def test_fission_uses_source_restrict_without_inventing_alias_promises():
    source = """void f(float* __restrict a,float* __restrict b,int n){
        for(int i=0;i<n;++i){a[i]=a[i]+b[i];b[i]=a[i]*2.0f;}}"""
    candidate = """void f(float* __restrict a,float* __restrict b,int n){
        for(int j=0;j<n;++j)a[j]=a[j]+b[j];
        for(int k=0;k<n;++k)b[k]=a[k]*2.0f;}"""
    assert audit(source, candidate, DOMAIN)["decision"] == "accepted"
    # With b=a+1, phase ordering changes values consumed by later iterations.
    source = source.replace(" __restrict", "")
    candidate = candidate.replace(" __restrict", "")
    assert audit(source, candidate, DOMAIN)["decision"] == "needs_review"


@pytest.mark.parametrize(
    "change",
    [
        lambda text: text.replace("a[k]*=2.0f", "a[k]*=3.0f"),
        lambda text: text.replace("k<n", "k<n-1"),
        lambda text: text.replace("int k=0", "unsigned short k=0"),
        lambda text: text.replace("a[k]*=2.0f", "a[k+1]*=2.0f"),
        lambda text: text.replace("k<n", "k+2147483647<n+2147483647"),
        lambda text: text.replace("for(int k", "a[0]=0.0f;for(int k"),
    ],
)
def test_fission_never_certifies_wrong_values_bounds_types_or_extra_writes(change):
    source = """void f(float*a,int n){for(int i=0;i<n;++i){
        a[i]+=1.0f;a[i]*=2.0f;}}"""
    candidate = """void f(float*a,int n){
        for(int j=0;j<n;++j)a[j]+=1.0f;
        for(int k=0;k<n;++k)a[k]*=2.0f;}"""
    assert audit(source, change(candidate), DOMAIN)["decision"] == "needs_review"


def test_fission_cannot_split_a_true_cross_iteration_recurrence():
    source = """void f(float*a,int n){for(int i=1;i<n;++i){
        a[i]+=1.0f;a[i]=a[i]+a[i-1];}}"""
    candidate = """void f(float*a,int n){
        for(int j=1;j<n;++j)a[j]+=1.0f;
        for(int k=1;k<n;++k)a[k]=a[k]+a[k-1];}"""
    assert audit(source, candidate, DOMAIN)["decision"] == "needs_review"


def test_fission_cannot_add_unused_reads_of_a_source_unused_pointer():
    source = """void f(float* __restrict a,float* __restrict b,int n){
        for(int i=0;i<n;++i){a[i]+=1.0f;a[i]*=2.0f;}}"""
    # Valid source calls may pass nullptr for unused b. Matching only the final
    # expression/store traces would overlook the new read and incorrectly
    # certify the candidate on that source domain.
    candidate = """void f(float* __restrict a,float* __restrict b,int n){
        for(int j=0;j<n;++j){float extra=b[j];a[j]+=1.0f;}
        for(int k=0;k<n;++k)a[k]*=2.0f;}"""
    proof = audit(source, candidate, DOMAIN)
    assert proof["decision"] == "needs_review"
    assert "read/write schedule" in proof["reason"]


def peeled_candidate(source, first="a[0]*=b[0];a[1]*=b[1];", start=2):
    before, after = source.split("// ISAC_TSVC_KERNEL_BEGIN\n")
    name = contract(source)["case_id"]
    return before + "// ISAC_TSVC_KERNEL_BEGIN\n" + (
        f"float {name}(int n,void* arg_info){{{first}"
        f"for(int j={start};j<n;++j)a[j]*=b[j];"
        "tsvc_observed_scalar=0.;return 0.;}"
    )


def test_constant_prefix_peeling_uses_pinned_positive_minimum_and_exact_tail():
    source = Path("eval/tsvc151/sources/vtv.cpp").read_text(encoding="utf-8")
    candidate = peeled_candidate(source)
    proof = audit(source, candidate, contract(source))
    assert proof["decision"] == "accepted"
    assert proof["family"] == "constant_prefix_peeling"
    assert proof["peeled_iterations"] == 2


@pytest.mark.parametrize(
    "first,start",
    [
        ("a[0]*=b[0];", 2),
        ("a[0]*=b[0];a[1]*=b[1];", 1),
        ("a[0]*=b[0];a[1]+=b[1];", 2),
        ("a[0]*=b[0];a[1]*=b[0];", 2),
        ("a[0]*=b[0];a[1]*=b[1];a[2]=0.0f;", 2),
        ("a[0]*=b[0];a[2147483647+1-2147483647]*=b[1];", 2),
    ],
)
def test_peeling_rejects_missing_duplicate_or_changed_iterations(first, start):
    source = Path("eval/tsvc151/sources/vtv.cpp").read_text(encoding="utf-8")
    candidate = peeled_candidate(source, first, start)
    assert audit(source, candidate, contract(source))["decision"] == "needs_review"


def test_unconditional_peeling_cannot_assume_nonzero_generic_size():
    source = "void f(float*a,float*b,int n){for(int i=0;i<n;++i)a[i]*=b[i];}"
    candidate = """void f(float*a,float*b,int n){a[0]*=b[0];
        for(int i=1;i<n;++i)a[i]*=b[i];}"""
    assert audit(source, candidate, DOMAIN)["decision"] == "needs_review"


def test_compound_assignment_and_float_initialization_are_not_a_simd_change():
    source = """float f(float*a,int n){float prod;prod=(float)1.;
        for(int i=0;i<n;++i)prod*=a[i];return prod;}"""
    candidate = """float f(float*a,int n){float prod=1.0f;
        for(int i=0;i<n;++i)prod=prod*a[i];return prod;}"""
    assert transformation_scope(source, candidate) != "changed_loop_code"


def test_immutable_pointer_names_do_not_change_the_numerical_loop():
    source = """void f(float*a,float*b,int n){
        for(int i=0;i<n-1;++i){a[i+1]=b[i];a[i]=b[i]+1.0f;}}"""
    candidate = """void f(float*a,float*b,int n){float*pa=a;float*pb=b;
        for(int i=0;i<n-1;++i){pa[i+1]=pb[i];pa[i]=pb[i]+1.0f;}}"""
    assert transformation_scope(source, candidate) != "changed_loop_code"
    shifted = candidate.replace("float*pb=b;", "float*pb=b+1;")
    assert transformation_scope(source, shifted) == "changed_loop_code"


def test_pointer_copy_keeps_the_captured_value_when_its_source_is_reassigned():
    source = """void f(float*a,float*b,int n){float*pa=a;a=b;
        for(int i=0;i<n;++i)pa[i]+=1.0f;}"""
    candidate = source.replace("pa[i]+=1.0f", "a[i]+=1.0f")
    # pa captures the original a; it is not an immutable name for a after a=b.
    assert transformation_scope(source, candidate) == "changed_loop_code"


def test_pure_typed_return_helper_expansion_is_screened_as_cosmetic():
    source = Path("eval/tsvc151/sources/s4121.cpp").read_text(encoding="utf-8")
    assert "f(b[i],c[i])" in source
    candidate = source.replace("f(b[i],c[i])", "b[i]*c[i]")
    assert transformation_scope(source, candidate) != "changed_loop_code"


@pytest.mark.parametrize(
    "source,candidate",
    [
        (
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i]+=a[i]*a[i];}",
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i]=(a[i]+a[i])*a[i];}",
        ),
        (
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i]=(a[i]+1.0f)+2.0f;}",
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i]=a[i]+(1.0f+2.0f);}",
        ),
        (
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i]*=(float).333;}",
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i]=a[i]*.333;}",
        ),
        (
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i++]+=1.0f;}",
            "void f(float*a,int n){for(int i=0;i<n;++i)a[i++]=a[i++]+1.0f;}",
        ),
    ],
)
def test_cosmetic_screen_never_normalizes_fp_reassociation_or_side_effects(
    source, candidate
):
    assert transformation_scope(source, candidate) == "changed_loop_code"
