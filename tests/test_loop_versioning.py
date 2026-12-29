from dataclasses import replace

from Backend.verification.expression_provenance import (
    DebugLocation,
    ExpressionAttribution,
    IRInstruction,
    MachineInstruction,
    emitted_simd_transitions,
)


def _versioned_ir() -> str:
    return """
define float @kernel() {
  %1 = icmp ult float* %a, %bend, !dbg !17
  %2 = icmp ult float* %b, %aend, !dbg !17
  %3 = and i1 %1, %2, !dbg !17
  br i1 %3, label %77, label %38, !dbg !17
38:
  %52 = fadd <8 x float> %42, %48, !dbg !28
  store <8 x float> %52, <8 x float>* %55, !alias.scope !22, !dbg !29
  br i1 %75, label %76, label %38, !dbg !18, !llvm.loop !42
77:
  %83 = fadd float %80, %82, !dbg !28
  br i1 %103, label %76, label %77, !dbg !17, !llvm.loop !50
76:
  ret float %83
}
!17 = !DILocation(line: 9, column: 1, scope: !9)
!18 = !DILocation(line: 9, column: 30, scope: !9)
!28 = !DILocation(line: 10, column: 15, scope: !9)
!29 = !DILocation(line: 10, column: 8, scope: !9)
!22 = !{!23}
!23 = distinct !{!23, !24}
!24 = distinct !{!24, !"LVerDomain"}
!42 = distinct !{!42, !17, !43, !45}
!50 = distinct !{!50, !17, !43, !45}
!43 = !DILocation(line: 12, column: 1, scope: !9)
!45 = !{!"llvm.loop.isvectorized", i32 1}
"""


def _attributions():
    location = DebugLocation(file="kernel.cpp", line=10, column=15)
    old = ExpressionAttribution(
        "expr_a", "a", "a", status="resolved", vectorized=False
    )
    vector_ir = IRInstruction(
        "kernel", "%52", "fadd", "add", 8, location, "%52 = fadd <8 x float>"
    )
    scalar_ir = IRInstruction(
        "kernel", "%83", "fadd", "add", 1, location, "%83 = fadd float"
    )
    packed = MachineInstruction(
        "kernel", "0xfb", "vaddps", "add", True, location, "fb: vaddps"
    )
    scalar = MachineInstruction(
        "kernel", "0x155", "vaddss", "add", False, location, "155: vaddss"
    )
    new = ExpressionAttribution(
        "expr_a",
        "a",
        "a",
        status="unknown",
        vectorized=None,
        reason="mixed_scalar_vector_provenance",
        ir_instructions=[vector_ir, scalar_ir],
        machine_instructions=[packed, scalar],
    )
    return [old], [new]


def test_cfg_bound_positive_and_comment_negative_control():
    before, after = _attributions()
    positive = emitted_simd_transitions(
        before, after, after_llvm_ir=_versioned_ir(), function="kernel"
    )["expr_a"]
    assert positive["transition"] == "gained"
    assert positive["loop_versioning"]["conditional_branch"]["block"] == "0"
    assert positive["loop_versioning"]["vector_blocks"] == ["38"]
    assert positive["loop_versioning"]["scalar_blocks"] == ["77"]
    assert positive["packed_ir_elf_linked"]
    assert positive["scalar_ir_elf_linked"]

    comment = emitted_simd_transitions(
        before,
        after,
        after_llvm_ir="; LVerDomain llvm.loop.isvectorized icmp ult float*",
        function="kernel",
    )["expr_a"]
    assert comment["transition"] == "unknown"


def test_neighboring_function_is_not_target_loop_versioning():
    before, after = _attributions()
    neighboring = _versioned_ir().replace("@kernel", "@helper")
    result = emitted_simd_transitions(
        before, after, after_llvm_ir=neighboring, function="kernel"
    )["expr_a"]
    assert result["transition"] == "unknown"
    assert result["loop_versioning"]["candidate_count"] == 0


def test_neighboring_loop_is_not_target_expression_versioning():
    before, after = _attributions()
    neighboring = _versioned_ir().replace("line: 9", "line: 90").replace(
        "line: 12", "line: 92"
    )
    result = emitted_simd_transitions(
        before, after, after_llvm_ir=neighboring, function="kernel"
    )["expr_a"]
    assert result["transition"] == "unknown"
    assert result["loop_versioning"]["candidate_count"] == 0


def test_ir_machine_source_mismatch_cannot_be_promoted():
    before, after = _attributions()
    after[0].machine_instructions[0] = replace(
        after[0].machine_instructions[0],
        location=DebugLocation(file="kernel.cpp", line=99, column=1),
    )
    result = emitted_simd_transitions(
        before, after, after_llvm_ir=_versioned_ir(), function="kernel"
    )["expr_a"]
    assert result["transition"] == "unknown"
    assert not result["packed_ir_elf_linked"]
