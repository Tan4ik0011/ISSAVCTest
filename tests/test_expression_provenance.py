import os
import shutil
from dataclasses import replace

import pytest

from Backend.analysis_pipeline import AnalysisPipeline
from Backend.analyzer import AnalyzerConfigurationError, AnalyzerEngine
from Backend.ast.ir import FunctionIR, LoopInfo, LoopIR, Signature
from Backend.verification.effect_ir import build_effect_ir
from Backend.verification.expression_provenance import (
    DebugLocation,
    ExpressionAttribution,
    IRInstruction,
    MachineInstruction,
    attribute_expressions,
    attribution_from_dict,
    build_clang_provenance,
    emitted_simd_transitions,
    parse_llvm_ir,
    parse_objdump,
    simd_transitions,
)

A = "a[i] += c[i] * d[i];"
B = "b[i] += c[i] * c[i];"


def make_loop(updates, *, var="i", line=10, same_line=False):
    separator = " " if same_line else "\n"
    body = separator.join(updates).replace("[i]", f"[{var}]")
    header = f"for (int {var} = 0; {var} < n; ++{var}) {{"
    return LoopInfo(
        id=f"kernel.cpp:{line}:1",
        induction_var=var,
        line=line,
        source_text=f"{header}\n  {body}\n}}",
    )


def effects_for(*loops):
    function = FunctionIR(signature=Signature(name="kernel"), loops=list(loops))
    effects, unsupported = build_effect_ir(function)
    assert not unsupported
    return effects


def llvm_fixture(vector=True):
    a_type = "<8 x float>" if vector else "float"
    return f"""
define void @kernel() {{
  %a0 = fadd {a_type} %x, %y, !dbg !10
  %a1 = fmul {a_type} %x, %y, !dbg !10
  %b0 = fadd float %x, %y, !dbg !11
  %b1 = fmul float %x, %y, !dbg !11
}}
!2 = !DIFile(filename: "kernel.cpp", directory: ".")
!10 = !DILocation(line: 11, column: 5, scope: !20)
!11 = !DILocation(line: 12, column: 5, scope: !20)
!20 = distinct !DISubprogram(name: "kernel", scope: !2, file: !2)
"""


def objdump_fixture(a_add="vaddps", a_mul="vmulps", duplicate=False):
    duplicated = "  18: 01 02 03          vaddps %ymm0,%ymm1,%ymm2\n" if duplicate else ""
    return f"""
0000000000000000 <kernel>:
kernel.cpp:11:5
  10: 01 02 03          {a_add} %ymm0,%ymm1,%ymm2
  14: 01 02 03          {a_mul} %ymm0,%ymm1,%ymm2
{duplicated}kernel.cpp:12:5
  20: 01 02 03          vaddss %xmm0,%xmm1,%xmm2
  24: 01 02 03          vmulss %xmm0,%xmm1,%xmm2
"""


def test_expression_ids_survive_fission_and_induction_rename():
    fused = effects_for(make_loop([A, B]))
    split = effects_for(
        make_loop([A], var="j", line=30),
        make_loop([B], var="k", line=50),
    )
    assert {item.destination: item.expression_id for item in fused} == {
        item.destination: item.expression_id for item in split
    }
    assert all("i" not in item.expression_id for item in fused)


def test_partial_effects_keep_array_ids_without_accepting_scalar_recurrence():
    function = FunctionIR(
        signature=Signature(name="kernel"),
        loops=[make_loop([A, "sum += a[i];", B])],
    )
    effects, unsupported = build_effect_ir(function)
    assert [item.destination for item in effects] == ["a", "b"]
    assert [item.reason for item in unsupported] == [
        "partial_effects_unsupported_statements_excluded"
    ]


def test_same_rhs_at_different_destinations_has_distinct_identity():
    effects = effects_for(make_loop([A, B]))
    assert effects[0].rhs != effects[1].rhs
    same_rhs = effects_for(make_loop([A, B.replace("c[i] * c[i]", "c[i] * d[i]")]))
    assert same_rhs[0].rhs == same_rhs[1].rhs
    assert same_rhs[0].expression_id != same_rhs[1].expression_id


def test_duplicate_semantic_identity_is_not_disambiguated_by_order():
    function = FunctionIR(
        signature=Signature(name="kernel"),
        loops=[make_loop([A]), make_loop([A], var="j", line=30), make_loop([B], line=50)],
    )
    effects, unsupported = build_effect_ir(function)
    assert [item.destination for item in effects] == ["b"]
    assert [item.loop_id for item in unsupported] == ["kernel.cpp:10:1", "kernel.cpp:30:1"]
    assert {item.reason for item in unsupported} == {
        "duplicate_semantic_expression_identity"
    }


def test_llvm_parser_retains_vector_width_location_and_inlining():
    instructions = parse_llvm_ir(
        llvm_fixture().replace("scope: !20)", "scope: !20, inlinedAt: !21)", 1)
        + "!21 = !DILocation(line: 90, column: 1, scope: !20)\n"
    )
    assert [(item.opcode, item.vector_width) for item in instructions] == [
        ("fadd", 8), ("fmul", 8), ("fadd", 1), ("fmul", 1),
    ]
    assert instructions[0].location.file == "kernel.cpp"
    assert (instructions[0].location.line, instructions[0].location.column) == (11, 5)
    assert instructions[0].location.inlined
    assert not instructions[-1].location.inlined


def test_objdump_parser_retains_elf_addresses_scalar_form_and_duplication():
    instructions = parse_objdump(objdump_fixture(duplicate=True))
    assert [(item.mnemonic, item.vectorized) for item in instructions] == [
        ("vaddps", True), ("vmulps", True), ("vaddps", True),
        ("vaddss", False), ("vmulss", False),
    ]
    assert [item.address for item in instructions] == [
        "0x10", "0x14", "0x18", "0x20", "0x24",
    ]
    assert instructions[2].location.line == 11


def test_complete_source_ir_machine_chain_resolves_per_expression_simd():
    effects = effects_for(make_loop([A, B]))
    results = attribute_expressions(
        effects, llvm_fixture(), objdump_fixture(duplicate=True), function="kernel",
    )
    assert [item.status for item in results] == ["resolved", "resolved"]
    assert [item.vectorized for item in results] == [True, False]
    assert all(item.reason == "source_ir_machine_agree" for item in results)
    assert len(results[0].ir_instructions) == 2
    assert [item.address for item in results[0].machine_instructions] == [
        "0x10", "0x14", "0x18",
    ]
    assert results[0].source.line == 11
    assert results[1].source.line == 12
    restored = attribution_from_dict(results[0].to_dict())
    assert [item.address for item in restored.machine_instructions] == [
        "0x10", "0x14", "0x18",
    ]
    assert restored.ir_instructions[0].location.line == 11


def test_mangled_clang_function_matches_demangled_machine_symbol():
    effects = effects_for(make_loop([A, B]))
    mangled = llvm_fixture().replace("@kernel()", "@_Z6kernelv()")
    results = attribute_expressions(
        effects, mangled, objdump_fixture(), function="kernel",
    )
    assert [item.status for item in results] == ["resolved", "resolved"]
    assert results[0].ir_instructions


def test_multiple_expressions_on_one_line_without_columns_are_unknown():
    effects = effects_for(make_loop([A, B], same_line=True))
    llvm_ir = llvm_fixture().replace("line: 12", "line: 11").replace(", column: 5", "")
    objdump = objdump_fixture().replace("kernel.cpp:12:5", "kernel.cpp:11").replace(
        "kernel.cpp:11:5", "kernel.cpp:11",
    )
    results = attribute_expressions(effects, llvm_ir, objdump, function="kernel")
    assert [item.status for item in results] == ["unknown", "unknown"]
    assert {item.reason for item in results} == {"ambiguous_source_expression"}
    assert all(item.vectorized is None for item in results)


@pytest.mark.parametrize("llvm_ir,objdump,reason", [
    (
        llvm_fixture(vector=False), objdump_fixture(),
        "backend_vectorization_requires_slp_analysis",
    ),
    (llvm_fixture(), objdump_fixture("vaddss", "vmulss"), "vector_ir_scalar_machine"),
])
def test_ir_machine_simd_disagreement_is_unknown(llvm_ir, objdump, reason):
    effects = effects_for(make_loop([A, B]))
    results = attribute_expressions(effects, llvm_ir, objdump, function="kernel")
    assert results[0].status == "unknown"
    assert results[0].reason == reason
    assert results[0].vectorized is None


def test_mixed_scalar_and_machine_duplicates_are_unknown():
    effects = effects_for(make_loop([A, B]))
    mixed = objdump_fixture(duplicate=True).replace("vaddps", "vaddss", 1)
    results = attribute_expressions(effects, llvm_fixture(), mixed, function="kernel")
    assert results[0].status == "unknown"
    assert results[0].reason == "mixed_scalar_vector_provenance"


def test_complete_chain_requires_every_source_operation():
    effects = effects_for(make_loop([A, B]))
    without_multiply = "\n".join(
        line for line in llvm_fixture().splitlines() if "fmul" not in line
    )
    results = attribute_expressions(effects, without_multiply, objdump_fixture())
    assert results[0].status == "unknown"
    assert results[0].reason == "ir_instruction_not_found"


def test_simd_transitions_preserve_unknown_and_unmatched_expressions():
    base = ExpressionAttribution("expr_a", "a", "a", status="resolved", vectorized=True)
    scalar = replace(base, vectorized=False)
    unknown = replace(base, status="unknown", vectorized=None, reason="ambiguous")
    assert simd_transitions([base], [base])["expr_a"]["transition"] == "retained"
    assert simd_transitions([base], [scalar])["expr_a"]["transition"] == "lost"
    assert simd_transitions([scalar], [base])["expr_a"]["transition"] == "gained"
    assert simd_transitions([scalar], [scalar])["expr_a"]["transition"] == "not_vectorized"
    assert simd_transitions([base], [unknown])["expr_a"]["transition"] == "unknown"
    unmatched = simd_transitions([base], [replace(base, expression_id="expr_b")])
    assert {item["transition"] for item in unmatched.values()} == {"unknown"}


def test_free_form_markers_do_not_replace_cfg_loop_versioning():
    old = ExpressionAttribution(
        "expr_a", "a", "a", status="resolved", vectorized=False
    )
    vector_ir = IRInstruction("kernel", "%v", "fadd", "add", 8, DebugLocation(), "v")
    scalar_ir = IRInstruction("kernel", "%s", "fadd", "add", 1, DebugLocation(), "s")
    packed = MachineInstruction(
        "kernel", "0x10", "vaddps", "add", True, DebugLocation(), "packed"
    )
    scalar = MachineInstruction(
        "kernel", "0x20", "vaddss", "add", False, DebugLocation(), "scalar"
    )
    new = ExpressionAttribution(
        "expr_a", "a", "a", status="unknown", vectorized=None,
        reason="mixed_scalar_vector_provenance",
        ir_instructions=[vector_ir, scalar_ir],
        machine_instructions=[packed, scalar],
    )
    versioned = "icmp ult float* %a, %b\nLVerDomain\nllvm.loop.isvectorized"
    result = emitted_simd_transitions(
        [old], [new], after_llvm_ir=versioned
    )["expr_a"]
    assert result["transition"] == "unknown"
    assert result["strict_transition"] == "unknown"
    assert result["scalar_fallback_preserved"]
    assert result["evidence_class"] == "insufficient_emitted_path_evidence"
    without_versioning = emitted_simd_transitions(
        [old], [new], after_llvm_ir="fadd <8 x float>"
    )["expr_a"]
    assert without_versioning["transition"] == "unknown"


def test_pipeline_degrades_to_unknown_when_native_provenance_fails(monkeypatch):
    function_ir = FunctionIR(
        signature=Signature(name="kernel"), loops=[make_loop([A])],
    )
    loop_ir = LoopIR(functions={"kernel": function_ir})

    def unavailable(_source, _function):
        raise RuntimeError("clang++ and objdump are required")

    monkeypatch.setattr(
        "Backend.analysis_pipeline.build_clang_provenance", unavailable,
    )
    result = AnalysisPipeline()._collect_expression_provenance("source", loop_ir)
    assert result["status"] == "unknown"
    assert result["functions"]["kernel"]["status"] == "unknown"
    assert result["functions"]["kernel"]["reason"] == "native_provenance_unavailable"
    assert result["functions"]["kernel"]["attributions"] == []


@pytest.mark.integration
def test_analyzer_exposes_opt_in_provenance_in_main_result(tmp_path, monkeypatch):
    source = (
        "void kernel(int n, float *a, float *b) {\n"
        "  for (int i = 0; i < n; ++i) {\n"
        "    a[i] += b[i] * b[i];\n"
        "  }\n"
        "}\n"
    )
    path = tmp_path / "kernel.cpp"
    path.write_text(source, encoding="utf-8")
    calls = []

    def fake_provenance(received_source, function):
        calls.append((received_source, function))
        return {
            "compiler": "Clang",
            "function": function,
            "status": "completed",
            "source_sha256": "a" * 64,
            "effects": [],
            "attributions": [],
            "scope": "no runtime-path or speedup claim",
        }

    monkeypatch.setattr(
        "Backend.analysis_pipeline.build_clang_provenance", fake_provenance,
    )
    try:
        result = AnalyzerEngine().analyze(
            path, annotate=False, collect_expression_provenance=True,
        )
    except AnalyzerConfigurationError as exc:
        pytest.skip(str(exc))
    assert calls == [(source, "kernel")]
    assert result.expression_provenance["status"] == "completed"
    assert result.expression_provenance["functions"]["kernel"]["source_sha256"] == "a" * 64
    assert result.to_dict()["expression_provenance"] == result.expression_provenance


@pytest.mark.integration
@pytest.mark.skipif(
    os.name != "posix" or not shutil.which("clang++") or not shutil.which("objdump"),
    reason="native Clang/ELF toolchain is required",
)
def test_native_clang_provenance_smoke(tmp_path):
    import clang.cindex

    from Backend.analyzer import setup_clang

    setup_clang()
    try:
        clang.cindex.Index.create()
    except clang.cindex.LibclangError:
        pytest.skip("working libclang is required")
    source = (
        "void kernel(int n, float *a, float *b, float *c, float *d) {\n"
        "  for (int i = 0; i < n; ++i) {\n"
        "    a[i] += c[i] * d[i];\n"
        "    b[i] += c[i] * c[i];\n"
        "  }\n"
        "}\n"
    )
    result = build_clang_provenance(source, "kernel", artifacts=tmp_path)
    assert result["status"] == "completed"
    assert len(result["effects"]) == 2
    assert len(result["attributions"]) == 2
    assert len(result["object_sha256"]) == 64
    assert result["scope"].endswith("no runtime-path or speedup claim")
    assert all(path.exists() for path in [
        tmp_path / "kernel.cpp", tmp_path / "kernel.ll", tmp_path / "kernel.o",
        tmp_path / "kernel.objdump.txt",
    ])
