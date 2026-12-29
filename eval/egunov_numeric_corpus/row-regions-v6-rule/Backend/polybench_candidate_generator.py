"""Deterministic source lowering for the bounded PolyBench planning portfolio.

This is a compiler-assisted SIMD probe, not the final hand-written AVX2
backend.  It preserves complete translation units, emits runtime no-overlap
guards plus scalar fallbacks, and lowers ordered regions leaf-by-leaf.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .ast.data_flow import DataFlowGraph
from .ast.ir import AccessType, FunctionIR, LoopInfo, MemoryRegionInfo


class CandidateGenerationError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class GeneratedCandidate:
    source: str
    transformed_loop_ids: tuple[str, ...]
    ordered: bool
    alias_guarded: bool
    scalarized_reductions: tuple[str, ...]
    lowering_backend: str = "omp_simd"


def _writes(access_type: AccessType) -> bool:
    return access_type in {AccessType.WRITE, AccessType.READ_WRITE}


def _reads(access_type: AccessType) -> bool:
    return access_type in {AccessType.READ, AccessType.READ_WRITE}


def _terminated(fragment: str) -> str:
    stripped = fragment.rstrip()
    if stripped.endswith((";", "}")):
        return fragment
    return fragment + ";"


def _safe_extent(region: MemoryRegionInfo) -> str:
    dimensions = tuple(item.strip() for item in region.dimensions if item.strip())
    if not dimensions:
        raise CandidateGenerationError(f"missing extent for {region.name}")
    if any(not re.fullmatch(r"[A-Za-z0-9_()+\-*/ ]+", item) for item in dimensions):
        raise CandidateGenerationError(f"unsafe extent expression for {region.name}")
    return " * ".join(f"({item})" for item in dimensions)


def _alias_guard(loop: LoopInfo, function: FunctionIR, suffix: str) -> tuple[str, str]:
    by_region: dict[str, list] = {}
    for access in loop.memory_accesses:
        name = access.memory_region or access.variable.split(".", 1)[0]
        by_region.setdefault(name, []).append(access)
    names = sorted(by_region)
    pairs: list[tuple[str, str]] = []
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            if any(_writes(item.access_type) for item in by_region[left] + by_region[right]):
                pairs.append((left, right))
    if not pairs:
        return "", "true"

    declarations: list[str] = []
    for name in sorted({item for pair in pairs for item in pair}):
        region = function.memory_regions.get(name)
        if region is None or not region.is_pointer:
            raise CandidateGenerationError(f"missing pointer region for {name}")
        extent = _safe_extent(region)
        declarations.extend((
            f"const uintptr_t _issavct_{suffix}_{name}_begin = "
            f"(uintptr_t)(const void*)({name});",
            f"const uintptr_t _issavct_{suffix}_{name}_end = "
            f"_issavct_{suffix}_{name}_begin + sizeof({region.dtype}) * ({extent});",
        ))
    checks = [
        f"((_issavct_{suffix}_{left}_end <= _issavct_{suffix}_{right}_begin) || "
        f"(_issavct_{suffix}_{right}_end <= _issavct_{suffix}_{left}_begin))"
        for left, right in pairs
    ]
    return "\n".join(declarations), " &&\n    ".join(checks)


def _scalarize_array_reduction(loop: LoopInfo) -> tuple[str, str | None]:
    """Replace one invariant array accumulator by a local scalar."""
    fragment = _terminated(loop.source_text)
    invariant_reads = {
        (access.variable, access.index_expr)
        for access in loop.memory_accesses
        if _reads(access.access_type)
        and not (access.affine and access.affine.depends_on_loop)
    }
    invariant_rw = [
        access for access in loop.memory_accesses
        if not (access.affine and access.affine.depends_on_loop)
        and (
            access.access_type == AccessType.READ_WRITE
            or (
                access.access_type == AccessType.WRITE
                and (access.variable, access.index_expr) in invariant_reads
            )
        )
    ]
    for access in invariant_rw:
        lhs_pattern = rf"(?P<lhs>{re.escape(access.variable)}(?:\s*\[[^\]]+\])+?)"
        compound = re.search(lhs_pattern + r"\s*\+=\s*(?P<rhs>[^;]+?);?$", fragment)
        assignment = None
        if compound is None:
            assignment = re.search(
                lhs_pattern + r"\s*=\s*(?P=lhs)\s*\+\s*(?P<rhs>[^;]+?);?$",
                fragment,
            )
        match = compound or assignment
        if match is None:
            continue
        lhs = match.group("lhs")
        rhs = match.group("rhs").strip()
        temp = "_issavct_acc"
        rewritten = fragment[:match.start()] + f"{temp} += {rhs};" + fragment[match.end():]
        dtype = access.dtype or "double"
        return (
            f"{dtype} {temp} = {lhs};\n"
            f"#pragma omp simd reduction(+:{temp})\n"
            f"{rewritten}\n"
            f"{lhs} = {temp};",
            lhs,
        )
    return fragment, None


def _loop_header(loop: LoopInfo) -> tuple[str, str, str]:
    match = re.search(
        r"for\s*\(\s*(?:int\s+)?(?P<iv>\w+)\s*=\s*(?P<lower>[^;]+);\s*"
        r"(?P=iv)\s*<\s*(?P<upper>[^;]+);\s*(?:\+\+(?P=iv)|(?P=iv)\+\+)\s*\)",
        loop.source_text,
    )
    if match is None:
        raise CandidateGenerationError(f"unsupported AVX2 loop header for {loop.id}")
    return match.group("iv"), match.group("lower").strip(), match.group("upper").strip()


def _avx2_traits(dtype: str) -> tuple[str, str, int]:
    if dtype == "float":
        return "__m256", "ps", 8
    if dtype == "double":
        return "__m256d", "pd", 4
    raise CandidateGenerationError(f"unsupported AVX2 dtype: {dtype}")


def _avx2_runtime_loop(
    *, iv: str, lower: str, upper: str, width: int,
    vector_body: str, scalar_body: str,
) -> str:
    return f"""{{
    int {iv} = {lower};
#if defined(__AVX2__)
    if (__builtin_cpu_supports(\"avx2\")) {{
        for (; {iv} + {width - 1} < {upper}; {iv} += {width}) {{
{_indent(vector_body, 12)}
        }}
    }}
#endif
    for (; {iv} < {upper}; ++{iv}) {{
        {scalar_body}
    }}
}}"""


def _render_avx2_stencil(loop: LoopInfo) -> str | None:
    iv, lower, upper = _loop_header(loop)
    statement = re.search(
        rf"(?P<dst>\w+)\s*\[\s*{iv}\s*\]\s*=\s*"
        rf"(?P<scale>[^;*]+?)\s*\*\s*\(\s*"
        rf"(?P<src>\w+)\s*\[\s*{iv}\s*-\s*1\s*\]\s*\+\s*"
        rf"(?P=src)\s*\[\s*{iv}\s*\]\s*\+\s*"
        rf"(?P=src)\s*\[\s*{iv}\s*\+\s*1\s*\]\s*\)\s*;?",
        loop.source_text,
    )
    if statement is None:
        return None
    dst, src = statement.group("dst"), statement.group("src")
    dtype = next(
        (item.dtype for item in loop.memory_accesses if item.variable == dst), "double"
    )
    vector_type, suffix, width = _avx2_traits(dtype)
    scale = statement.group("scale").strip()
    body = f"""const {vector_type} v_left = _mm256_loadu_{suffix}(&{src}[{iv} - 1]);
const {vector_type} v_center = _mm256_loadu_{suffix}(&{src}[{iv}]);
const {vector_type} v_right = _mm256_loadu_{suffix}(&{src}[{iv} + 1]);
const {vector_type} v_sum = _mm256_add_{suffix}(
    _mm256_add_{suffix}(v_left, v_center), v_right);
const {vector_type} v_result = _mm256_mul_{suffix}(
    _mm256_set1_{suffix}(({dtype})({scale})), v_sum);
_mm256_storeu_{suffix}(&{dst}[{iv}], v_result);"""
    return _avx2_runtime_loop(
        iv=iv, lower=lower, upper=upper, width=width, vector_body=body,
        scalar_body=_terminated(statement.group(0).strip()),
    )


def _render_avx2_row_elementwise(loop: LoopInfo) -> str | None:
    iv, lower, upper = _loop_header(loop)
    statement = re.search(
        rf"(?P<dst>\w+)\s*\[\s*(?P<row>\w+)\s*\]\s*\[\s*{iv}\s*\]\s*=\s*"
        rf"(?P<scale>\w+)\s*\*\s*\(\s*"
        rf"(?P<left>\w+)\s*\[\s*(?P=row)\s*\]\s*\[\s*{iv}\s*\]\s*\+\s*"
        rf"(?P<right>\w+)\s*\[\s*(?P=row)\s*\]\s*\[\s*{iv}\s*\]\s*\)\s*;?",
        loop.source_text,
    )
    if statement is None:
        return None
    dst, row = statement.group("dst"), statement.group("row")
    left, right, scale = (
        statement.group("left"), statement.group("right"), statement.group("scale")
    )
    dtype = next(
        (item.dtype for item in loop.memory_accesses if item.variable == dst), "float"
    )
    vector_type, suffix, width = _avx2_traits(dtype)
    body = f"""const {vector_type} v_left = _mm256_loadu_{suffix}(&{left}[{row}][{iv}]);
const {vector_type} v_right = _mm256_loadu_{suffix}(&{right}[{row}][{iv}]);
const {vector_type} v_result = _mm256_mul_{suffix}(
    _mm256_set1_{suffix}({scale}), _mm256_add_{suffix}(v_left, v_right));
_mm256_storeu_{suffix}(&{dst}[{row}][{iv}], v_result);"""
    return _avx2_runtime_loop(
        iv=iv, lower=lower, upper=upper, width=width, vector_body=body,
        scalar_body=_terminated(statement.group(0).strip()),
    )


def _render_avx2_row_dot(loop: LoopInfo) -> tuple[str, str] | None:
    iv, lower, upper = _loop_header(loop)
    statement = re.search(
        rf"(?P<dst>\w+\s*\[\s*(?P<row>\w+)\s*\])\s*=\s*(?P=dst)\s*\+\s*"
        rf"(?P<matrix>\w+)\s*\[\s*(?P=row)\s*\]\s*\[\s*{iv}\s*\]\s*\*\s*"
        rf"(?P<vector>\w+)\s*\[\s*{iv}\s*\]\s*;?",
        loop.source_text,
    )
    if statement is None:
        return None
    dst, row = statement.group("dst"), statement.group("row")
    matrix, vector = statement.group("matrix"), statement.group("vector")
    dtype = next(
        (item.dtype for item in loop.memory_accesses if item.variable == matrix), "double"
    )
    vector_type, suffix, width = _avx2_traits(dtype)
    lanes = f"_issavct_lanes_{iv}"
    code = f"""{{
    {dtype} _issavct_acc = {dst};
    int {iv} = {lower};
#if defined(__AVX2__)
    if (__builtin_cpu_supports(\"avx2\")) {{
        {vector_type} _issavct_vacc = _mm256_setzero_{suffix}();
        for (; {iv} + {width - 1} < {upper}; {iv} += {width}) {{
            const {vector_type} _issavct_va = _mm256_loadu_{suffix}(&{matrix}[{row}][{iv}]);
            const {vector_type} _issavct_vb = _mm256_loadu_{suffix}(&{vector}[{iv}]);
            _issavct_vacc = _mm256_add_{suffix}(
                _issavct_vacc, _mm256_mul_{suffix}(_issavct_va, _issavct_vb));
        }}
        {dtype} {lanes}[{width}];
        _mm256_storeu_{suffix}({lanes}, _issavct_vacc);
        for (int _issavct_lane = 0; _issavct_lane < {width}; ++_issavct_lane)
            _issavct_acc += {lanes}[_issavct_lane];
    }}
#endif
    for (; {iv} < {upper}; ++{iv})
        _issavct_acc += {matrix}[{row}][{iv}] * {vector}[{iv}];
    {dst} = _issavct_acc;
}}"""
    return code, dst


def _render_avx2_reverse_dot(loop: LoopInfo) -> tuple[str, str] | None:
    iv, lower, upper = _loop_header(loop)
    if lower != "0":
        return None
    statement = re.search(
        rf"(?P<acc>\w+)\s*\+=\s*"
        rf"(?P<reverse>\w+)\s*\[\s*{re.escape(upper)}\s*-\s*{iv}\s*-\s*1\s*\]"
        rf"\s*\*\s*(?P<forward>\w+)\s*\[\s*{iv}\s*\]\s*;?",
        loop.source_text,
    )
    if statement is None:
        return None
    accumulator = statement.group("acc")
    reverse, forward = statement.group("reverse"), statement.group("forward")
    reverse_access = next(
        (item for item in loop.memory_accesses if item.variable == reverse), None
    )
    if (
        reverse_access is None
        or not reverse_access.index_range_proven
        or reverse_access.offset_range != ("0", f"{upper} - 1")
    ):
        raise CandidateGenerationError(f"reverse_range_unproven:{loop.id}")
    dtype = reverse_access.dtype
    vector_type, suffix, width = _avx2_traits(dtype)
    if dtype == "float":
        permutation = (
            "_mm256_permutevar8x32_ps(_issavct_reverse_raw, "
            "_mm256_setr_epi32(7, 6, 5, 4, 3, 2, 1, 0))"
        )
    else:
        permutation = "_mm256_permute4x64_pd(_issavct_reverse_raw, 0x1B)"
    code = f"""{{
    int {iv} = 0;
#if defined(__AVX2__)
    if (__builtin_cpu_supports(\"avx2\")) {{
        {vector_type} _issavct_vsum0 = _mm256_setzero_{suffix}();
        {vector_type} _issavct_vsum1 = _mm256_setzero_{suffix}();
        for (; {iv} + {2 * width - 1} < {upper}; {iv} += {2 * width}) {{
            {vector_type} _issavct_reverse_raw = _mm256_loadu_{suffix}(
                &{reverse}[{upper} - {iv} - {width}]);
            {vector_type} _issavct_reverse = {permutation};
            const {vector_type} _issavct_forward = _mm256_loadu_{suffix}(&{forward}[{iv}]);
            _issavct_vsum0 = _mm256_add_{suffix}(
                _issavct_vsum0,
                _mm256_mul_{suffix}(_issavct_reverse, _issavct_forward));

            _issavct_reverse_raw = _mm256_loadu_{suffix}(
                &{reverse}[{upper} - {iv} - {2 * width}]);
            _issavct_reverse = {permutation};
            const {vector_type} _issavct_forward1 = _mm256_loadu_{suffix}(
                &{forward}[{iv} + {width}]);
            _issavct_vsum1 = _mm256_add_{suffix}(
                _issavct_vsum1,
                _mm256_mul_{suffix}(_issavct_reverse, _issavct_forward1));
        }}
        _issavct_vsum0 = _mm256_add_{suffix}(_issavct_vsum0, _issavct_vsum1);
        {dtype} _issavct_lanes[{width}];
        _mm256_storeu_{suffix}(_issavct_lanes, _issavct_vsum0);
        for (int _issavct_lane = 0; _issavct_lane < {width}; ++_issavct_lane)
            {accumulator} += _issavct_lanes[_issavct_lane];
    }}
#endif
    for (; {iv} < {upper}; ++{iv})
        {accumulator} += {reverse}[{upper} - {iv} - 1] * {forward}[{iv}];
}}"""
    return code, accumulator


def _render_polybench_avx2(loop: LoopInfo) -> tuple[str, str | None]:
    reverse_dot = _render_avx2_reverse_dot(loop)
    if reverse_dot is not None:
        return reverse_dot
    stencil = _render_avx2_stencil(loop)
    if stencil is not None:
        return stencil, None
    row_elementwise = _render_avx2_row_elementwise(loop)
    if row_elementwise is not None:
        return row_elementwise, None
    row_dot = _render_avx2_row_dot(loop)
    if row_dot is not None:
        return row_dot
    raise CandidateGenerationError(f"unsupported_avx2_pattern:{loop.id}")


def _fast_loop(
    loop: LoopInfo, dfg: DataFlowGraph, *, backend: str,
) -> tuple[str, str | None]:
    if backend == "avx2":
        return _render_polybench_avx2(loop)
    if backend != "omp_simd":
        raise CandidateGenerationError(f"unsupported lowering backend: {backend}")
    scalar_reductions = dfg.scalar_reductions.get(loop.id, [])
    if scalar_reductions:
        update = scalar_reductions[0]
        operator = update.reduction_op or "+"
        return (
            f"#pragma omp simd reduction({operator}:{update.target})\n{loop.source_text}",
            update.target,
        )
    scalarized, target = _scalarize_array_reduction(loop)
    if target is not None:
        return scalarized, target
    return f"#pragma omp simd\n{_terminated(loop.source_text)}", None


def _indent(text: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line if line else line for line in text.splitlines())


def _replacement(
    loop: LoopInfo,
    function: FunctionIR,
    dfg: DataFlowGraph,
    *,
    alias_guard: bool,
    index: int,
    backend: str,
) -> tuple[str, str | None]:
    fast, scalarized = _fast_loop(loop, dfg, backend=backend)
    marker = f"ISSAVCT_POLYBENCH_CANDIDATE_V1_{index}"
    if not alias_guard:
        return f"/* {marker} */\n{fast}", scalarized
    declarations, condition = _alias_guard(loop, function, str(index))
    if not declarations:
        return f"/* {marker}: alias guard unnecessary */\n{fast}", scalarized
    replacement = f"""{{
    /* {marker} */
{_indent(declarations, 4)}
    const int _issavct_no_overlap_{index} =
#if defined(ISSAVCT_FORCE_ALIAS_FALLBACK)
        0;
#else
        {condition};
#endif
    if (_issavct_no_overlap_{index}) {{
{_indent(fast, 8)}
    }} else {{
        /* ISSAVCT_ALIAS_FALLBACK_PATH */
{_indent(_terminated(loop.source_text), 8)}
    }}
}}"""
    return replacement, scalarized


def _source_offset(source: str, loop: LoopInfo) -> int:
    lines = source.splitlines(keepends=True)
    if not 1 <= loop.line <= len(lines):
        raise CandidateGenerationError(f"invalid source line for {loop.id}")
    offset = sum(len(item) for item in lines[: loop.line - 1]) + max(0, loop.col - 1)
    if source[offset: offset + 3] != "for":
        nearby = source.find("for", sum(len(item) for item in lines[: loop.line - 1]))
        if nearby < 0:
            raise CandidateGenerationError(f"cannot locate loop {loop.id}")
        offset = nearby
    return offset


def lower_ordered_region_source(
    source: str,
    function: FunctionIR,
    dfg: DataFlowGraph,
    target_loop_ids: tuple[str, ...],
    *,
    alias_guard: bool,
    backend: str = "omp_simd",
) -> GeneratedCandidate:
    """Lower leaf loops in source order without merging their semantics."""
    loops = [function.loop_map[item] for item in target_loop_ids]
    if not loops:
        raise CandidateGenerationError("ordered region has no target loops")
    edits: list[tuple[int, int, str]] = []
    scalarized: list[str] = []
    for index, loop in enumerate(loops):
        replacement, target = _replacement(
            loop, function, dfg, alias_guard=alias_guard, index=index,
            backend=backend,
        )
        if target:
            scalarized.append(target)
        start = _source_offset(source, loop)
        end = start + len(loop.source_text)
        if source[start:end] != loop.source_text:
            raise CandidateGenerationError(f"source span mismatch for {loop.id}")
        indent = " " * max(0, loop.col - 1)
        replacement = replacement.replace("\n", "\n" + indent)
        edits.append((start, end, replacement))

    result = source
    for start, end, replacement in sorted(edits, reverse=True):
        result = result[:start] + replacement + result[end:]
    if alias_guard and "#include <stdint.h>" not in result:
        result = "#include <stdint.h>\n" + result
    if backend == "avx2" and "#include <immintrin.h>" not in result:
        result = "#include <immintrin.h>\n" + result
    return GeneratedCandidate(
        source=result,
        transformed_loop_ids=tuple(loop.id for loop in loops),
        ordered=len(loops) > 1,
        alias_guarded=alias_guard,
        scalarized_reductions=tuple(scalarized),
        lowering_backend=backend,
    )
