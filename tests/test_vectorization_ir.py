from __future__ import annotations

from types import SimpleNamespace

from Backend.ast.ir import (
    AccessPatternKind,
    AccessType,
    LoopInfo,
    MemoryAccessInfo,
)
from Backend.evidence_pack import EvidencePackBuilder
from Backend.llm_eval import _evidence_for_case, load_eval_corpus
from Backend.llm_plan import trusted_strategies
from Backend.vectorization_ir import (
    AlignmentState,
    AlignmentGuarantee,
    MemoryVectorPlan,
    VectorAccessKind,
    access_patterns_from_loop,
)


def _case(case_id: str):
    return next(item for item in load_eval_corpus() if item.case_id == case_id)


def test_access_pattern_ir_carries_memory_geometry() -> None:
    loop = LoopInfo(
        id="kernel.cpp:10:3",
        induction_var="j",
        is_tiled=True,
        tile_size=32,
        inner_step=1,
        first_block_offset=16,
        memory_accesses=[MemoryAccessInfo(
            variable="a",
            index_expr="i * lda + j",
            access_type=AccessType.READ,
            pattern=AccessPatternKind.SEQUENTIAL,
            stride=1,
            dtype="float",
            alignment=32,
            first_element_offset=4,
            leading_dim="lda",
        )],
    )

    access = access_patterns_from_loop(loop)[0]

    assert access.kind is VectorAccessKind.ROW_MAJOR
    assert access.inner_stride == 1
    assert access.block_stride == "lda"
    assert access.alignment == 32
    assert access.alignment_state is AlignmentState.STATICALLY_MISALIGNED
    assert access.first_element_offset == 4
    assert access.first_block_offset == 16
    assert access.leading_dimension == "lda"
    assert access.alignment_guarantee is AlignmentGuarantee.TYPE_ONLY


def test_evidence_pack_exposes_access_pattern_ir() -> None:
    loop = LoopInfo(
        id="kernel.cpp:1:1",
        induction_var="i",
        source_text="for (int i = 0; i < n; ++i) out[i] = in[i];",
        memory_accesses=[MemoryAccessInfo(
            variable="in", index_expr="i", pattern=AccessPatternKind.SEQUENTIAL,
            stride=1, alignment=4, first_element_offset=0,
        )],
    )

    evidence = EvidencePackBuilder().build(loop, levels={3})

    assert evidence.access_patterns[0].kind is VectorAccessKind.CONTIGUOUS
    assert evidence.access_patterns[0].ref in evidence.reference_ids()
    assert '"access_patterns"' in evidence.to_prompt_json()


def test_only_scoped_alignment_fact_upgrades_simd_alignment_guarantee() -> None:
    loop = LoopInfo(
        id="kernel.cpp:1:1", induction_var="i",
        source_text="for (int i = 0; i < n; ++i) out[i] = in[i];",
        memory_accesses=[MemoryAccessInfo(
            variable="in", index_expr="i", pattern=AccessPatternKind.SEQUENTIAL,
            stride=1, alignment=4, first_element_offset=0,
        )],
    )
    fact = SimpleNamespace(
        fact_type="has_aligned_access",
        attributes={
            "loop_id": loop.id,
            "variables": ["in"],
            "alignments": {"in": 64},
        },
        confidence=1.0,
        source="extractor",
    )

    evidence = EvidencePackBuilder().build(loop, levels={3}, facts=(fact,))
    access = evidence.access_patterns[0]

    assert access.alignment == 64
    assert access.alignment_state is AlignmentState.ALIGNED
    assert access.alignment_guarantee is AlignmentGuarantee.ASSUMED


def test_all_existing_trusted_families_have_valid_memory_plan() -> None:
    expected_families = {
        "simple_array": "elementwise",
        "aliasing": "elementwise",
        "branching": "masked",
        "reduction": "reduction",
    }
    for case_id, family in expected_families.items():
        case = _case(case_id)
        source, evidence = _evidence_for_case(case)
        strategies = trusted_strategies(source, evidence, case.level)
        assert strategies
        assert all(item.plan is not None for item in strategies.values())
        assert all(not item.plan.validation_errors() for item in strategies.values())
        assert all(item.plan.family == family for item in strategies.values())


def test_alias_guard_plan_requires_fallback_and_runtime_check() -> None:
    case = _case("aliasing")
    source, evidence = _evidence_for_case(case)
    item = trusted_strategies(source, evidence, case.level)[
        "trusted.portable.elementwise.alias_guarded"
    ]

    assert item.plan.alias_guard
    assert item.plan.scalar_fallback
    assert "runtime_no_overlap" in item.plan.required_checks


def test_invalid_reduction_plan_is_rejected() -> None:
    plan = MemoryVectorPlan(
        strategy_id="invalid", level=4, family="reduction",
        backend="portable_simd", accesses=(), scalar_fallback=True,
        remainder="scalar_epilogue",
    )

    assert "reduction plan requires an operator" in plan.validation_errors()
