import pytest

from Backend.structural_audit import audit

DOMAIN = {"size_parameter": "n", "size_domain": "non-negative sizes"}
SOURCE = """void f(float*a,const float*b,const float*c,int n){
for(int i=0;i<n;++i){float v=b[i];{float unused=c[i];}a[i]=v;}}"""
TAIL = "for(;j<n;++j){float v=b[j];{float unused=c[j];}a[j]=v;}"


def candidate(body):
    return (
        "void f(float*a,const float*b,const float*c,int n){int j=0;"
        "for(;j<=n-2;j+=2){" + body + "}" + TAIL + "}"
    )


def test_inner_declaration_cannot_replace_the_outer_value_after_its_block():
    wrong = candidate(
        "float v=c[j];{float v=b[j];}a[j]=v;"
        "float extra=c[j+1];a[j+1]=b[j+1];"
    )
    # At n=2 and b={1,2}, c={3,4}, the candidate writes 3 to a[0].
    # Both implementations read the same addresses around each store, so the
    # alias schedule alone cannot detect this lexical-binding error.
    result = audit(SOURCE, wrong, DOMAIN)
    assert result["decision"] == "needs_review"
    assert "FP expression" in result["reason"]


def test_correct_shadowing_keeps_the_outer_value_alive_after_its_block():
    correct = candidate(
        "float v=b[j];{float v=c[j];}a[j]=v;"
        "float extra=c[j+1];a[j+1]=b[j+1];"
    )
    assert audit(SOURCE, correct, DOMAIN)["decision"] == "accepted"


def test_assignment_in_a_nested_block_updates_the_referenced_outer_declaration():
    source = """void f(float*a,const float*b,int n){
    for(int i=0;i<n;++i){float v=b[i];{v=v+1.0f;}a[i]=v;}}"""
    unrolled = """void f(float*a,const float*b,int n){int j=0;
    for(;j<=n-2;j+=2){
        float first=b[j];{first=first+1.0f;}a[j]=first;
        float second=b[j+1];{second=second+1.0f;}a[j+1]=second;
    }
    for(;j<n;++j){float v=b[j];{v=v+1.0f;}a[j]=v;}}"""
    assert audit(source, unrolled, DOMAIN)["decision"] == "accepted"


@pytest.mark.parametrize("dtype", ["unsigned short", "unsigned int", "long"])
def test_original_induction_outside_the_int_domain_requires_separate_review(dtype):
    source = (
        "void f(float*a,const float*b,int n){"
        "for(" + dtype + " i=0;i<n;++i)a[i]=b[i];}"
    )
    unrolled = """void f(float*a,const float*b,int n){int j=0;
    for(;j<=n-2;j+=2){a[j]=b[j];a[j+1]=b[j+1];}
    for(;j<n;++j)a[j]=b[j];}"""
    # At n=65536 an unsigned-short original wraps and continues indefinitely,
    # while an int candidate finishes. Do not execute that native workload.
    result = audit(source, unrolled, DOMAIN)
    assert result["decision"] == "needs_review"
    assert result["status"] == "unsupported"
    assert "Unsupported induction type" in result["reason"]
    assert audit(source.replace(dtype + " i", "int i"), unrolled, DOMAIN)[
        "decision"
    ] == "accepted"


def test_candidate_induction_has_the_same_type_restriction_as_the_original():
    source = "void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=b[i];}"
    candidate_code = """void f(float*a,const float*b,int n){
    for(unsigned short j=0;j<=n-2;j+=2){a[j]=b[j];a[j+1]=b[j+1];}
    for(int j=0;j<n;++j)a[j]=b[j];}"""
    result = audit(source, candidate_code, DOMAIN)
    assert result["decision"] == "needs_review"
    assert result["status"] == "unsupported"
    assert "Unsupported induction type" in result["reason"]


@pytest.mark.parametrize("overflow_location", ["source", "tail"])
def test_intermediate_guard_overflow_is_checked_outside_the_vector_loop(overflow_location):
    source = "void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=b[i];}"
    unrolled = """void f(float*a,const float*b,int n){int j=0;
    for(;j<=n-2;j+=2){a[j]=b[j];a[j+1]=b[j+1];}
    for(;j<n;++j)a[j]=b[j];}"""
    if overflow_location == "source":
        source = source.replace("i<n", "i+2147483647<n+2147483647")
    else:
        unrolled = unrolled.replace("j<n", "j+2147483647<n+2147483647")
    result = audit(source, unrolled, DOMAIN)
    assert result["decision"] == "needs_review"
    assert "overflow" in result["reason"]


PLAIN_SOURCE = "void f(float*a,const float*b,int n){for(int i=0;i<n;++i)a[i]=b[i];}"
PLAIN_UNROLL = """void f(float*a,const float*b,int n){int j=0;
for(;j<=n-2;j+=2){a[j]=b[j];a[j+1]=b[j+1];}
for(;j<n;++j)a[j]=b[j];}"""


@pytest.mark.parametrize("location", ["source", "candidate"])
def test_shadowed_induction_cannot_be_used_as_the_outer_iteration_index(location):
    source, unrolled = PLAIN_SOURCE, PLAIN_UNROLL
    if location == "source":
        source = source.replace("a[i]=b[i];", "{{int i=0;a[i]=b[i];}}")
    else:
        unrolled = unrolled.replace("{a[j]=b[j];", "{int j=0;a[j]=b[j];")
    result = audit(source, unrolled, DOMAIN)
    assert result["decision"] == "needs_review"
    assert result["status"] == "unsupported"
    assert "Shadowed induction binding" in result["reason"]


@pytest.mark.parametrize("location", ["source", "candidate"])
def test_shadowed_pointer_cannot_reuse_the_parameter_memory_identity(location):
    source, unrolled = PLAIN_SOURCE, PLAIN_UNROLL
    if location == "source":
        source = source.replace("a[i]=b[i];", "{const float*b=a;a[i]=b[i];}")
    else:
        unrolled = unrolled.replace("{a[j]=b[j];", "{const float*b=a;a[j]=b[j];")
    result = audit(source, unrolled, DOMAIN)
    assert result["decision"] == "needs_review"
    assert result["status"] == "unsupported"
    assert result["reason"] == "Shadowed size or pointer domain binding: b"


@pytest.mark.parametrize("location", ["source_header", "source_body", "candidate_body"])
def test_shadowed_size_cannot_reuse_the_parameter_domain(location):
    source, unrolled = PLAIN_SOURCE, PLAIN_UNROLL
    if location == "source_header":
        source = source.replace("int i=0;i<n;++i", "int n=0;n<n;++n")
        source = source.replace("a[i]=b[i]", "a[n]=b[n]")
    elif location == "source_body":
        source = source.replace("a[i]=b[i];", "{int n=0;a[i]=b[i];}")
    else:
        unrolled = unrolled.replace("{a[j]=b[j];", "{int n=0;a[j]=b[j];")
    result = audit(source, unrolled, DOMAIN)
    assert result["decision"] == "needs_review"
    assert result["status"] == "unsupported"
    assert result["reason"] == "Shadowed size or pointer domain binding: n"
