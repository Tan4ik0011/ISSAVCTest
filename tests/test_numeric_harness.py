from Backend.numeric_harness import compare_observables,build_program_harness,select_program_harness,compare_numeric_console_line
from Backend.egunov_optimizer import function_assembly
import pytest

def observed(before,after,result="F64:0x1p+0",stderr=""):
 return "ISAC_BEFORE\n"+before+"\nISAC_CALL\nRESULT\n"+result+"\nISAC_AFTER\n"+after+"\n\nISAC_STDERR\n"+stderr

def test_live_values_tolerance_and_readonly_bits_are_separate():
 a=observed("F64:0x1p+0","F64:0x1p+1")
 b=observed("F64:0x1p+0","F64:0x1.0000000000001p+1")
 assert compare_observables(a,b)["correct"]
 unchanged=observed("F64:0x1p+0","F64:0x1p+0")
 touched=observed("F64:0x1p+0","F64:0x1.0000000000001p+0")
 assert compare_observables(unchanged,touched)["reason"]=="unchanged_storage_modified"

def test_empty_outputs_do_not_assume_zero_coefficient():
 a=observed("S:0","S:0",result="F64:0x1.cp+2")
 assert compare_observables(a,a)["correct"]
 assert not compare_observables(a,observed("S:0","S:0",result="F64:0x0p+0"))["correct"]

def test_all_external_text_and_stderr_are_observed():
 a=observed("S:0","S:0",stderr="hello\n")
 assert compare_observables(a,a)["correct"]
 assert compare_observables(a,observed("S:0","S:0",stderr="world\n"))["reason"]=="stderr_changed"

def test_container_resize_compares_new_shape_and_all_values():
 a=observed("S:1\nF32:0x1p+0","S:2\nF32:0x1p+0\nF32:0x1p+1")
 assert compare_observables(a,a)["correct"]
 b=observed("S:1\nF32:0x1p+0","S:2\nF32:0x1p+0\nF32:0x1p+2")
 assert not compare_observables(a,b)["correct"]

def test_program_keeps_main_implicit_return_and_rejects_unknown_file_contract():
 fn={"name":"main","kind":"FUNCTION_DECL","return_kind":"INT","parameters":[],"usr":"main","file_effects":[]}
 selected=select_program_harness({"function_records":[fn]})
 code,metadata=build_program_harness("untouched.cpp",selected,"c++")
 assert "#define main" not in code
 assert "__real_main" in code and "__wrap_main" in code
 assert metadata["all_argument_storage_observed"] is False
 with pytest.raises(ValueError,match="file contract|input/output-file contract"):
  select_program_harness({"function_records":[{**fn,"file_effects":["fopen"]}]})

def test_assembly_normalization_keeps_operands_after_labels():
 a="f:\n vmovsd .LC0(%rip), %xmm0\n vaddpd %ymm0, %ymm1, %ymm2\n .size f, .-f\n"
 b=a.replace(".LC0",".LC123")
 c=b.replace("%xmm0","%xmm7")
 assert function_assembly(a,"f")["instruction_sha256"]==function_assembly(b,"f")["instruction_sha256"]
 assert function_assembly(a,"f")["instruction_sha256"]!=function_assembly(c,"f")["instruction_sha256"]
 assert function_assembly(a,"f")["packed_fp_instructions"]==1

def test_decimal_console_values_use_requested_double_tolerance():
 assert compare_numeric_console_line("x[1] = 6184645.6091102613","x[1] = 6184645.6091102622")
 assert not compare_numeric_console_line("x[1] = 1.0","x[2] = 1.0")
 assert not compare_numeric_console_line("err=0","err=0.0")
 assert not compare_numeric_console_line("value=-0.510186","value=-0.510185")
 assert not compare_numeric_console_line("address=0xabcdef","address=0xabcdea")
 assert not compare_numeric_console_line("x=1.0 good","x=1.0 fail")

def test_clang_commented_function_label_is_parsed():
 code="f: # @f\n vaddpd %ymm0, %ymm1, %ymm2\n .size f, .Lfunc_end0-f\n"
 assert function_assembly(code,"f")["available"]
