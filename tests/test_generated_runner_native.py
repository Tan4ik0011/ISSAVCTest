"""Adversarial execution checks for the new harness; require Linux toolchain."""
import os
import shutil
from pathlib import Path

import pytest

from Backend.benchmarker import BenchmarkEngine
from Backend.generated_runner import run_generated_job

pytestmark = pytest.mark.skipif(os.name != "posix" or not shutil.which("g++") or not shutil.which("clang++"),
                                reason="requires isolated Linux GCC/Clang toolchain")

COPY = "void copy(double* a,const double* b,int n){for(int i=0;i<n;++i)a[i]=b[i];}"
BLEND = "void blend(const double* __restrict cond,const double* __restrict a,const double* __restrict b,double* __restrict c,int n){for(int i=0;i<n;++i)c[i]=cond[i]>0.0?a[i]:b[i];}"


def engine():
    return BenchmarkEngine(sandbox_uid=10002 if os.geteuid() == 0 else None,
                           sandbox_gid=10002 if os.geteuid() == 0 else None,
                           performance_samples=9, adaptive_max_samples=9, warmup_samples=1, benchmark_iterations=1)


def test_empty_copy_is_a_real_counterexample():
    result = run_generated_job(engine(), COPY, "void copy(double* a,const double* b,int n){}")
    assert result["validation_passed"] is False
    failed = [c for r in result["sanitizers"] for c in r["cases"] if not c["valid"]]
    assert failed and failed[0]["counterexample"]["first_buffer"] == "a"
    assert failed[0]["counterexample"]["first_expected"] != failed[0]["counterexample"]["first_actual"]


def test_skipped_blocks_in_model_blend_are_rejected():
    candidate = """#include <immintrin.h>
void blend(const double* __restrict cond,const double* __restrict a,const double* __restrict b,double* __restrict c,int n){
int i=0;for(;i<=n-32;i+=32){_mm256_storeu_pd(c+i,_mm256_blendv_pd(_mm256_loadu_pd(a+i),_mm256_loadu_pd(b+i),_mm256_loadu_pd(cond+i)));}
for(;i<n;++i)c[i]=cond[i]>0.0?a[i]:b[i];} """
    result = run_generated_job(engine(), BLEND, candidate)
    assert result["validation_passed"] is False
    assert any(c["counterexample"] for r in result["sanitizers"] for c in r["cases"] if not c["valid"])


def test_correct_masked_blend_handles_nan_tail_and_offsets():
    candidate = """#include <immintrin.h>
void blend(const double* __restrict cond,const double* __restrict a,const double* __restrict b,double* __restrict c,int n){
int i=0;for(;i<=n-4;i+=4){__m256d mask=_mm256_cmp_pd(_mm256_loadu_pd(cond+i),_mm256_setzero_pd(),_CMP_GT_OQ);
_mm256_storeu_pd(c+i,_mm256_blendv_pd(_mm256_loadu_pd(b+i),_mm256_loadu_pd(a+i),mask));}
for(;i<n;++i)c[i]=cond[i]>0.0?a[i]:b[i];} """
    result = run_generated_job(engine(), BLEND, candidate)
    assert result.get("validation_passed") is True, result
    assert result["compiler_feedback"]["packed_simd_present"] is True
    cases = {c["case_id"] for r in result["sanitizers"] for c in r["cases"]}
    assert {"offset_2_extended", "offset_3_extended", "special_fp_extended", "size_33_extended"} <= cases


@pytest.mark.parametrize("filename", ["e41_leading_vectors.cpp", "e47_column_major_rows.cpp", "e44_float_rows.cpp"])
def test_matrix_baseline_passes_exact_and_padding_checks(filename):
    source = (Path(__file__).parents[1] / "examples" / filename).read_text()
    result = run_generated_job(engine(), source, source)
    assert result.get("validation_passed") is True, result
    assert result["harness_contract"]["kind"] == "matrix_dot_update"
    assert result["verification_matrix"]["verified"] is True
    assert result["benchmark_geometry"]["rows"] == 64
    assert len(result["sanitizers"][0]["cases"]) > 70


def test_column_major_wrong_layout_is_rejected():
    source = (Path(__file__).parents[1] / "examples/e47_column_major_rows.cpp").read_text()
    candidate = source.replace("i * lda + row", "row * lda + i")
    result = run_generated_job(engine(), source, candidate)
    assert result.get("validation_passed") is not True, result


def test_matrix_out_of_bounds_reports_input_and_memory_access():
    source = (Path(__file__).parents[1] / "examples/e47_column_major_rows.cpp").read_text()
    candidate = """#include <immintrin.h>
void column_major_projection(double* matrix,const double* vector,int rows,int lda,int start,int n,double gamma){
for(int row=0;row<rows;++row){__m256d dot=_mm256_setzero_pd();
for(int i=start;i<n;i+=4)dot=_mm256_add_pd(dot,_mm256_mul_pd(_mm256_loadu_pd(matrix+i*lda+row),_mm256_loadu_pd(vector+i)));
double lanes[4];_mm256_storeu_pd(lanes,dot);double sum=(lanes[0]+lanes[1]+lanes[2]+lanes[3])*gamma;
for(int i=start;i<n;i+=4)_mm256_storeu_pd(matrix+i*lda+row,_mm256_sub_pd(_mm256_loadu_pd(matrix+i*lda+row),_mm256_mul_pd(_mm256_set1_pd(sum),_mm256_loadu_pd(vector+i))));}}
"""
    result = run_generated_job(engine(), source, candidate)
    assert result["validation_passed"] is False
    assert result["failure_stage"] == "sanitizer"
    failure = result["execution_failure"]
    assert failure["kind"] == "out_of_bounds", result
    assert failure["tool"] == "ASan" and failure["location"] == "candidate"
    assert failure["access_bytes"] == 32
    assert len(failure["arguments"]) == 9 and failure["case_id"]
    assert not result["results"]  # Incorrect code never reaches timing.


def test_matrix_noop_does_not_pass_on_identical_inputs():
    source = (Path(__file__).parents[1] / "examples/e47_column_major_rows.cpp").read_text()
    candidate = source[:source.index("{")] + "{}"
    result = run_generated_job(engine(), source, candidate)
    assert result["validation_passed"] is False
    failed = [c for r in result["sanitizers"] for c in r["cases"] if not c["valid"]]
    assert any(c["counterexample"]["first_buffer"] == "matrix" for c in failed)


def test_matrix_candidate_cannot_modify_const_vector():
    source = (Path(__file__).parents[1] / "examples/e47_column_major_rows.cpp").read_text()
    candidate = source[:source.rfind("}")] + "const_cast<double*>(vector)[0]=123.0;\n}"
    result = run_generated_job(engine(), source, candidate)
    assert result["validation_passed"] is False
    failed = [c for r in result["sanitizers"] for c in r["cases"] if not c["valid"]]
    assert any(c["counterexample"]["first_buffer"] == "vector" for c in failed)


def test_simd_rows_without_alias_fallback_are_rejected():
    source = (Path(__file__).parents[1] / "examples/e47_column_major_rows.cpp").read_text()
    candidate = """#include <immintrin.h>
void column_major_projection(double* matrix,const double* vector,int rows,int lda,int start,int n,double gamma){
int row=0;for(;row<=rows-4;row+=4){__m256d dot=_mm256_setzero_pd();
for(int i=start;i<n;++i)dot=_mm256_add_pd(dot,_mm256_mul_pd(_mm256_loadu_pd(matrix+i*lda+row),_mm256_set1_pd(vector[i])));
dot=_mm256_mul_pd(dot,_mm256_set1_pd(gamma));
for(int i=start;i<n;++i)_mm256_storeu_pd(matrix+i*lda+row,_mm256_sub_pd(_mm256_loadu_pd(matrix+i*lda+row),_mm256_mul_pd(dot,_mm256_set1_pd(vector[i]))));}
for(;row<rows;++row){double dot=0;for(int i=start;i<n;++i)dot+=matrix[i*lda+row]*vector[i];dot*=gamma;
for(int i=start;i<n;++i)matrix[i*lda+row]-=dot*vector[i];}}
"""
    result = run_generated_job(engine(), source, candidate)
    assert result["validation_passed"] is False, result
    failed = [c for r in result["sanitizers"] for c in r["cases"] if not c["valid"]]
    assert failed and all(int(c["arguments"][6]) != 0 for c in failed)
