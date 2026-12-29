"""PatternMatcher - structural matching on LoopIR and AST facts.

The matcher deliberately avoids source-wide regex heuristics. It consumes the
facts produced by LoopIRExtractor: memory accesses, scalar updates, calls and
control-flow markers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .data_flow import DataFlowAnalyzer, DataFlowGraph
from .ir import (
    AccessPatternKind,
    AccessType,
    DependenceKind,
    ExpressionNode,
    FunctionIR,
    LoopInfo,
    LoopShape,
    MemoryAccessInfo,
    ScalarUpdateInfo,
)


@dataclass(slots=True)
class MatchResult:
    """Result of matching a loop against a known computational pattern."""

    pattern_name: str = "unknown"
    confidence: float = 0.0
    loop_id: str = ""
    matched: bool = False
    is_parallel_safe: bool = False
    is_vectorizable: bool = False
    needs_outer_parallel: bool = False
    needs_reduction: bool = False
    reduction_vars: list[str] = field(default_factory=list)
    reduction_op: str = ""
    has_pointer_swap: bool = False
    swap_vars: tuple[str, str, str] = ("", "", "")
    alignment_needed: bool = False
    restrict_needed: bool = False


class PatternMatcher:
    """Match FunctionIR against known HPC loop patterns."""

    def __init__(self, func_ir: FunctionIR, dfg: DataFlowGraph):
        self.func_ir = func_ir
        self.dfg = dfg

    def match_all(self) -> list[MatchResult]:
        results: list[MatchResult] = []
        for loop in self.func_ir.loops:
            self._match_recursive(loop, results)
        return results

    def _match_recursive(
        self, loop: LoopInfo, results: list[MatchResult]
    ) -> None:
        result = self._match_loop(loop)
        if result and result.matched:
            results.append(result)
            loop.pattern_name = result.pattern_name
            loop.pattern_confidence = result.confidence
            loop.reduction_vars = result.reduction_vars
            loop.reduction_op = result.reduction_op
            loop.has_pointer_swap = result.has_pointer_swap
        for nested in loop.nested:
            self._match_recursive(nested, results)

    def _match_loop(self, loop: LoopInfo) -> MatchResult | None:
        for method in [
            self._check_jacobi_2d,
            self._check_stencil_2d_5pt,
            self._check_recurrence,
            self._check_daxpy,
            self._check_dot_product,
            self._check_sum_reduction,
            self._check_max_min_reduction,
            self._check_copy_fill,
            self._check_matrix_multiply,
            self._check_matrix_vector,
            self._check_histogram,
            self._check_stencil_1d,
            self._check_gauss_seidel,
            # Specialized patterns (пункт 10)
            self._check_spmv,
            self._check_fft_butterfly,
            self._check_sort,
            self._check_nbody,
        ]:
            result = method(loop)
            if result and result.matched:
                return result
        return self._generic_analysis(loop)

    def _check_jacobi_2d(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape not in (LoopShape.TWO_D_PERFECT, LoopShape.TWO_D_IMPERFECT):
            return None
        if not self.dfg.has_pointer_swap or not self._has_5pt_stencil_access(loop):
            return None

        confidence = 0.95 if loop.induction_var in {
            "iter", "it", "t", "iteration"
        } else 0.8
        return MatchResult(
            pattern_name="jacobi_2d",
            confidence=confidence,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=False,
            is_vectorizable=True,
            needs_outer_parallel=True,
            has_pointer_swap=True,
            swap_vars=self.dfg.swap_variables,
        )

    def _check_stencil_2d_5pt(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape not in (LoopShape.TWO_D_PERFECT, LoopShape.TWO_D_IMPERFECT):
            return None
        if self.dfg.has_pointer_swap or not self._has_5pt_stencil_access(loop):
            return None
        return MatchResult(
            pattern_name="stencil_2d_5pt",
            confidence=0.9,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=True,
            is_vectorizable=True,
        )

    def _check_stencil_1d(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D or not loop.induction_var:
            return None

        offsets: set[int] = set()
        for acc in loop.memory_accesses:
            offset = self._access_affine_offset(acc, loop.induction_var)
            if offset is not None:
                offsets.add(offset)

        if {-1, 0, 1}.issubset(offsets):
            confidence = 0.9
        elif {0, 1}.issubset(offsets) or {0, -1}.issubset(offsets):
            confidence = 0.8
        else:
            return None
        return MatchResult(
            pattern_name="stencil_1d",
            confidence=confidence,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=True,
            is_vectorizable=True,
        )

    def _check_daxpy(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None

        written_vars: set[str] = set()
        read_vars: set[str] = set()
        var_accesses: dict[str, list[MemoryAccessInfo]] = {}
        for acc in loop.memory_accesses:
            var_accesses.setdefault(acc.variable, []).append(acc)
            if acc.access_type in (AccessType.WRITE, AccessType.READ_WRITE):
                written_vars.add(acc.variable)
            if acc.access_type in (AccessType.READ, AccessType.READ_WRITE):
                read_vars.add(acc.variable)

        core_vars = written_vars & read_vars
        if len(core_vars) != 1:
            return None
        core_var = next(iter(core_vars))
        core_accs = var_accesses.get(core_var, [])
        write_indices = {
            a.index_expr for a in core_accs
            if a.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
        }
        read_indices = {
            a.index_expr for a in core_accs
            if a.access_type in (AccessType.READ, AccessType.READ_WRITE)
        }
        if not (write_indices & read_indices):
            return None

        core_index = next(iter(write_indices))
        if ", " in core_index:
            return None
        if loop.induction_var and not self._has_identifier(core_index, loop.induction_var):
            return None
        if not (read_vars - {core_var}):
            return None

        return MatchResult(
            pattern_name="daxpy",
            confidence=0.8,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=True,
            is_vectorizable=True,
        )

    def _check_sum_reduction(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None

        pure_write_vars: set[str] = set()
        rw_vars: set[str] = set()
        read_only_vars: set[str] = set()
        for acc in loop.memory_accesses:
            if acc.access_type == AccessType.WRITE:
                pure_write_vars.add(acc.variable)
            elif acc.access_type == AccessType.READ_WRITE:
                rw_vars.add(acc.variable)
            if acc.access_type == AccessType.READ:
                read_only_vars.add(acc.variable)

        if rw_vars and not pure_write_vars and read_only_vars:
            var = next(iter(rw_vars))
            return self._reduction_result(loop, "sum_reduction", [var], "+", 0.85, True)

        for update in loop.scalar_updates:
            if not self._is_additive_reduction(update):
                continue
            if self._expr_array_refs(update.rhs.root):
                return self._reduction_result(
                    loop, "sum_reduction", [update.target], "+", 0.85, True
                )
            non_loop_scalars = [
                item for item in update.rhs.identifiers
                if item not in {update.target, loop.induction_var}
            ]
            if "*" in update.rhs.operators and len(non_loop_scalars) >= 2:
                return self._reduction_result(
                    loop, "sum_reduction", [update.target], "+", 0.8, True
                )

        return None

    def _check_max_min_reduction(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None

        for update in loop.scalar_updates:
            if update.target == loop.induction_var:
                continue
            if not update.is_true_reduction:
                continue
            min_max_op = update.reduction_op if update.reduction_op in ("max", "min") else update.min_max_op
            if min_max_op in ("max", "min"):
                return self._reduction_result(
                    loop,
                    f"{min_max_op}_reduction",
                    [update.target],
                    min_max_op,
                    0.85,
                    False,
                )
        return None

    def _check_dot_product(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None

        all_written = {
            acc.variable for acc in loop.memory_accesses
            if acc.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
        }
        read_only_vars = {
            acc.variable for acc in loop.memory_accesses
            if acc.access_type == AccessType.READ
        }
        if all_written or len(read_only_vars) < 2:
            return None

        for update in loop.scalar_updates:
            if not self._is_additive_reduction(update):
                continue
            if self._has_product_of_arrays(update.rhs.root):
                return self._reduction_result(
                    loop, "dot_product", [update.target], "+", 0.85, True
                )
        return None

    def _check_recurrence(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None
        if any(
            dep.source_loop_id == loop.id
            and dep.is_loop_carried
            and dep.distance == 1
            and dep.kind not in (DependenceKind.POINTER_SWAP, DependenceKind.REDUCTION)
            for dep in self.dfg.dependences
        ):
            return MatchResult(
                pattern_name="recurrence",
                confidence=0.9,
                loop_id=loop.id,
                matched=True,
                is_parallel_safe=False,
                is_vectorizable=False,
            )
        return None

    def _check_gauss_seidel(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape not in (LoopShape.ONE_D, LoopShape.TWO_D_PERFECT):
            return None
        if not self.dfg.has_loop_carried(loop.id):
            return None
        writes = {
            acc.variable for acc in loop.memory_accesses
            if acc.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
        }
        reads = {
            acc.variable for acc in loop.memory_accesses
            if acc.access_type in (AccessType.READ, AccessType.READ_WRITE)
        }
        if writes & reads:
            return MatchResult(
                pattern_name="gauss_seidel",
                confidence=0.75,
                loop_id=loop.id,
                matched=True,
                is_parallel_safe=False,
                is_vectorizable=False,
            )
        return None

    def _check_copy_fill(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None

        write_vars: set[str] = set()
        rw_vars: set[str] = set()
        read_vars: set[str] = set()
        for acc in loop.memory_accesses:
            if acc.access_type == AccessType.WRITE:
                write_vars.add(acc.variable)
            elif acc.access_type == AccessType.READ_WRITE:
                rw_vars.add(acc.variable)
            if acc.access_type in (AccessType.READ, AccessType.READ_WRITE):
                read_vars.add(acc.variable)

        all_written = write_vars | rw_vars
        if len(write_vars) == 1 and not read_vars and not rw_vars:
            w_var = next(iter(write_vars))
            w_indices = {
                a.index_expr for a in loop.memory_accesses
                if a.variable == w_var and a.access_type == AccessType.WRITE
            }
            if w_indices and ", " not in next(iter(w_indices)):
                return MatchResult(
                    pattern_name="fill",
                    confidence=0.85,
                    loop_id=loop.id,
                    matched=True,
                    is_parallel_safe=True,
                    is_vectorizable=True,
                )

        if len(all_written) == 1 and len(read_vars) == 1:
            w_var = next(iter(all_written))
            r_var = next(iter(read_vars))
            if w_var == r_var:
                return None
            w_accs = [
                a for a in loop.memory_accesses
                if a.variable == w_var
                and a.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
            ]
            r_accs = [
                a for a in loop.memory_accesses
                if a.variable == r_var
                and a.access_type in (AccessType.READ, AccessType.READ_WRITE)
            ]
            if w_accs and r_accs and ", " not in w_accs[0].index_expr:
                if ", " not in r_accs[0].index_expr:
                    return MatchResult(
                        pattern_name="copy",
                        confidence=0.85,
                        loop_id=loop.id,
                        matched=True,
                        is_parallel_safe=True,
                        is_vectorizable=True,
                    )
        return None

    def _check_matrix_multiply(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape not in (
            LoopShape.THREE_D_IMPERFECT,
            LoopShape.THREE_D_PERFECT,
            LoopShape.TWO_D_PERFECT,
        ):
            return None

        two_d_write: list[MemoryAccessInfo] = []
        two_d_read: list[MemoryAccessInfo] = []
        for acc in self._collect_accesses(loop):
            if ", " not in acc.index_expr:
                continue
            if acc.access_type in (AccessType.WRITE, AccessType.READ_WRITE):
                two_d_write.append(acc)
            if acc.access_type in (AccessType.READ, AccessType.READ_WRITE):
                two_d_read.append(acc)

        if not two_d_write or len(two_d_read) < 2:
            return None
        if len({a.variable for a in two_d_write + two_d_read}) < 3:
            return None
        if loop.induction_var and not any(
            self._has_identifier(a.index_expr, loop.induction_var)
            for a in two_d_write
        ):
            return None

        return MatchResult(
            pattern_name="matrix_multiply",
            confidence=0.85,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=True,
            is_vectorizable=True,
        )

    def _check_matrix_vector(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape not in (LoopShape.TWO_D_PERFECT, LoopShape.TWO_D_IMPERFECT):
            return None

        one_d = [a for a in loop.memory_accesses if ", " not in a.index_expr]
        two_d = [a for a in loop.memory_accesses if ", " in a.index_expr]
        one_d_written = [
            a for a in one_d if a.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
        ]
        two_d_read = [
            a for a in two_d if a.access_type in (AccessType.READ, AccessType.READ_WRITE)
        ]
        if one_d_written and two_d_read:
            if loop.induction_var and any(
                self._has_identifier(a.index_expr, loop.induction_var)
                for a in one_d_written
            ):
                return MatchResult(
                    pattern_name="matrix_vector",
                    confidence=0.8,
                    loop_id=loop.id,
                    matched=True,
                    is_parallel_safe=True,
                    is_vectorizable=True,
                )
        return None

    def _check_histogram(self, loop: LoopInfo) -> MatchResult | None:
        if loop.shape != LoopShape.ONE_D:
            return None
        for acc in loop.memory_accesses:
            if acc.access_type not in (AccessType.WRITE, AccessType.READ_WRITE):
                continue
            if acc.pattern in (AccessPatternKind.GATHER, AccessPatternKind.SCATTER):
                return MatchResult(
                    pattern_name="histogram",
                    confidence=0.9,
                    loop_id=loop.id,
                    matched=True,
                    is_parallel_safe=False,
                    is_vectorizable=False,
                )
        return None

    def _has_5pt_stencil_access(self, loop: LoopInfo) -> bool:
        accesses = self._collect_accesses(loop)
        outer_iv = loop.induction_var or ""
        inner_iv = loop.nested[0].induction_var if loop.nested else ""
        if not outer_iv or not inner_iv:
            return False

        has_center = False
        has_outer_neighbor = False
        has_inner_neighbor = False
        for acc in accesses:
            idx = acc.index_expr
            if self._has_identifier(idx, outer_iv) and self._has_identifier(idx, inner_iv):
                has_center = True
            if self._has_symbol_offset(idx, outer_iv, 1) or self._has_symbol_offset(
                idx, outer_iv, -1
            ):
                has_outer_neighbor = True
            if self._has_symbol_offset(idx, inner_iv, 1) or self._has_symbol_offset(
                idx, inner_iv, -1
            ):
                has_inner_neighbor = True

        if has_center and has_outer_neighbor and has_inner_neighbor:
            return True

        offsets: dict[str, set[str]] = {}
        for acc in accesses:
            parsed = self._split_base_offset(acc.index_expr)
            if parsed:
                base, offset = parsed
                offsets.setdefault(base, set()).add(offset)
        for offs in offsets.values():
            has_unit = "+1" in offs or "-1" in offs
            has_stride = any(item not in {"+1", "-1"} for item in offs)
            if has_unit and has_stride:
                return True
        return False

    def _generic_analysis(self, loop: LoopInfo) -> MatchResult:
        has_loop_carried = self.dfg.has_loop_carried(loop.id)
        has_swap = self.dfg.has_pointer_swap
        return MatchResult(
            pattern_name="generic",
            confidence=0.3,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=not has_loop_carried and not has_swap,
            is_vectorizable=not has_loop_carried,
            has_pointer_swap=has_swap,
        )

    @staticmethod
    def _walk_expression(node: ExpressionNode | None):
        if node is None:
            return
        stack = [node]
        while stack:
            cur = stack.pop()
            yield cur
            stack.extend(reversed(cur.children))

    @classmethod
    def _expr_array_refs(cls, node: ExpressionNode | None) -> list[str]:
        refs: list[str] = []
        for item in cls._walk_expression(node):
            if item.kind == "subscript" and item.spelling and item.spelling not in refs:
                refs.append(item.spelling)
        return refs

    @classmethod
    def _is_additive_reduction(cls, update: ScalarUpdateInfo) -> bool:
        return (
            update.target
            and update.reduction_op == "+"
            and update.is_true_reduction
            and update.target not in update.rhs.arrays
        )

    @classmethod
    def _has_product_of_arrays(cls, node: ExpressionNode | None) -> bool:
        for item in cls._walk_expression(node):
            if item.kind != "binary" or item.operator != "*":
                continue
            if len(item.children) < 2:
                continue
            left = set(cls._expr_array_refs(item.children[0]))
            right = set(cls._expr_array_refs(item.children[1]))
            if left and right and not (left == right and len(left) == 1):
                return True
        return False

    @staticmethod
    def _reduction_result(
        loop: LoopInfo,
        name: str,
        variables: list[str],
        op: str,
        confidence: float,
        vectorizable: bool,
    ) -> MatchResult:
        return MatchResult(
            pattern_name=name,
            confidence=confidence,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=True,
            is_vectorizable=vectorizable,
            needs_reduction=True,
            reduction_vars=variables,
            reduction_op=op,
        )

    def _collect_accesses(self, loop: LoopInfo) -> list[MemoryAccessInfo]:
        result = list(loop.memory_accesses)
        for child in loop.nested:
            result.extend(self._collect_accesses(child))
        return result

    @staticmethod
    def _affine_offset(index_expr: str, induction_var: str) -> int | None:
        coeff, offset = DataFlowAnalyzer._extract_affine(index_expr, induction_var)
        if coeff == 1 and offset is not None:
            return offset
        return None

    @staticmethod
    def _access_affine_offset(access: MemoryAccessInfo, induction_var: str) -> int | None:
        affine = getattr(access, "affine", None)
        if affine and affine.is_affine and affine.terms.get(induction_var) in {"1", "+1"}:
            try:
                return int(affine.offset, 0)
            except (TypeError, ValueError):
                pass
        return PatternMatcher._affine_offset(
            getattr(access, "normalized_index", "") or access.index_expr,
            induction_var,
        )

    @staticmethod
    def _compact_index(text: str) -> str:
        return "".join(ch for ch in text if not ch.isspace() and ch not in "()")

    @staticmethod
    def _identifiers(text: str) -> set[str]:
        identifiers: set[str] = set()
        current: list[str] = []
        for ch in text:
            if ch == "_" or ch.isalnum():
                current.append(ch)
                continue
            if current:
                token = "".join(current)
                if token[0].isalpha() or token[0] == "_":
                    identifiers.add(token)
                current.clear()
        if current:
            token = "".join(current)
            if token[0].isalpha() or token[0] == "_":
                identifiers.add(token)
        return identifiers

    @classmethod
    def _has_identifier(cls, text: str, name: str) -> bool:
        return name in cls._identifiers(text)

    @classmethod
    def _has_symbol_offset(cls, text: str, symbol: str, offset: int) -> bool:
        compact = cls._compact_index(text)
        if offset > 0:
            return f"{symbol}+{offset}" in compact
        return f"{symbol}{offset}" in compact

    @classmethod
    def _split_base_offset(cls, text: str) -> tuple[str, str] | None:
        compact = cls._compact_index(text)
        for index in range(len(compact) - 1, 0, -1):
            op = compact[index]
            if op not in "+-":
                continue
            base = compact[:index]
            value = compact[index + 1:]
            if base.isidentifier() and (value.isidentifier() or value.isdigit()):
                return base, f"{op}{value}"
        return None

    # ── Specialized pattern detectors (пункт 10) ─────────────────────

    def _check_spmv(self, loop: LoopInfo) -> MatchResult | None:
        """Sparse Matrix-Vector product: y[i] += A[i][j] * x[j] or CSR.

        Detects either:
        1. Dense 2D A[i][j] with 1D read x[j] and write y[i]
        2. Indirect access pattern (GATHER/SCATTER from CSR format)
        """
        if loop.shape not in (LoopShape.ONE_D, LoopShape.TWO_D_PERFECT):
            return None

        accesses = self._collect_accesses(loop)

        # Count 1D vs 2D accesses
        one_d = [a for a in accesses if ", " not in a.index_expr]
        two_d = [a for a in accesses if ", " in a.index_expr]

        if loop.shape == LoopShape.TWO_D_PERFECT:
            # Dense SpMV via 2D matrix: need a write to a 1D array,
            # a 1D read for the vector, and a 2D read for the matrix
            one_d_written = [
                a for a in one_d
                if a.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
            ]
            one_d_read = [
                a for a in one_d
                if a.access_type in (AccessType.READ, AccessType.READ_WRITE)
            ]
            two_d_read = [
                a for a in two_d
                if a.access_type in (AccessType.READ, AccessType.READ_WRITE)
            ]
            if one_d_written and one_d_read and two_d_read:
                # Ensure we have at least 3 distinct variables (y, x, A)
                all_vars = (
                    {a.variable for a in one_d_written}
                    | {a.variable for a in one_d_read}
                    | {a.variable for a in two_d_read}
                )
                if len(all_vars) >= 3:
                    return MatchResult(
                        pattern_name="spmv",
                        confidence=0.8,
                        loop_id=loop.id,
                        matched=True,
                        is_parallel_safe=True,
                        is_vectorizable=True,
                        needs_reduction=True,
                        reduction_vars=[a.variable for a in one_d_written],
                        reduction_op="+",
                    )

        elif loop.shape == LoopShape.ONE_D:
            # CSR SpMV: indirect access pattern (gather)
            has_gather = any(
                a.pattern == AccessPatternKind.GATHER
                and a.access_type == AccessType.READ
                for a in accesses
            )
            has_scatter = any(
                a.pattern == AccessPatternKind.SCATTER
                for a in accesses
            )
            has_read_write = any(
                a.access_type == AccessType.READ_WRITE
                for a in accesses
            )
            if has_gather and has_read_write:
                return MatchResult(
                    pattern_name="spmv_csr",
                    confidence=0.85,
                    loop_id=loop.id,
                    matched=True,
                    is_parallel_safe=False,
                    is_vectorizable=False,
                    needs_reduction=True,
                    reduction_vars=[a.variable for a in accesses if a.access_type == AccessType.READ_WRITE],
                    reduction_op="+",
                )

        return None

    def _check_fft_butterfly(self, loop: LoopInfo) -> MatchResult | None:
        """Cooley-Tukey FFT butterfly: stride-doubling pattern.

        Typical form:
          for (int len = 2; len <= N; len *= 2)
            for (int i = 0; i < N; i += len)
              for (int j = 0; j < len/2; j++)
                butterfly(a[i+j], a[i+j+len/2])

        Key indicators:
        - Nested loops where inner step relates to outer bound
        - Stride not equal to 1 somewhere (stride access)
        - Same array accessed at offset i+j and i+j+half
        """
        if loop.shape not in (LoopShape.TWO_D_PERFECT, LoopShape.THREE_D_PERFECT,
                              LoopShape.THREE_D_IMPERFECT):
            return None

        # Check for stride-based access or step != 1
        has_stride = loop.step and loop.step > 1
        if loop.nested:
            has_stride = has_stride or any(
                getattr(n, 'step', 1) and n.step > 1 for n in loop.nested
            )

        # Also detect doubling pattern in bounds: incr = len * 2 etc.
        source_text = getattr(loop, 'source_text', '') or ''
        has_doubling = bool(re.search(r'\b(len|step|stride|incr|m|k)\s*\*=\s*2\b', source_text))
        has_factor2 = bool(re.search(r'(\*2|/=2|>>1|<<1)', source_text))

        if not has_stride and not has_doubling and not has_factor2:
            return None

        # Check same array on both sides with offset patterns
        writes = {
            a.variable for a in self._collect_accesses(loop)
            if a.access_type in (AccessType.WRITE, AccessType.READ_WRITE)
        }
        reads = {
            a.variable for a in self._collect_accesses(loop)
            if a.access_type in (AccessType.READ, AccessType.READ_WRITE)
        }

        shared_arrays = writes & reads
        if not shared_arrays:
            return None

        confidence = 0.7
        if has_doubling:
            confidence = 0.85
        elif has_stride and len(shared_arrays) <= 2:
            confidence = 0.75

        return MatchResult(
            pattern_name="fft_butterfly",
            confidence=confidence,
            loop_id=loop.id,
            matched=True,
            is_parallel_safe=False,
            is_vectorizable=False,
            needs_outer_parallel=True,
        )

    def _check_nbody(self, loop: LoopInfo) -> MatchResult | None:
        """N-body pairwise interaction: f(p[i], p[j]).

        Typical form:
          for i in range(N):
            for j in range(N):
              force[i] += kernel(p[i], p[j])

        Key indicators:
        - 2D perfect nest
        - Access to same array with BOTH induction vars (p[i], p[j])
        - Read-write accumulation pattern
        """
        if loop.shape != LoopShape.TWO_D_PERFECT:
            return None

        # Look for same array accessed with both i and j
        inner = loop.nested[0] if loop.nested else None
        outer_iv = loop.induction_var or ""
        inner_iv = inner.induction_var if inner else ""

        if not outer_iv or not inner_iv:
            return None

        outputs: set[str] = set()
        for acc in inner.memory_accesses:
            if (
                acc.access_type != AccessType.READ_WRITE
                or self._access_affine_offset(acc, outer_iv) != 0
                or self._has_identifier(acc.index_expr, inner_iv)
            ):
                continue
            for use in inner.scalar_uses:
                if use.role != "memory_write_rhs" or use.statement_idx != acc.statement_idx:
                    continue
                pair_indices: dict[str, set[str]] = {}
                for node in self._walk_expression(use.expression.root):
                    if node.kind != "subscript" or not node.spelling or not node.children:
                        continue
                    index = node.children[-1].text
                    for induction, other in ((outer_iv, inner_iv), (inner_iv, outer_iv)):
                        if (
                            self._affine_offset(index, induction) == 0
                            and not self._has_identifier(index, other)
                        ):
                            pair_indices.setdefault(node.spelling, set()).add(induction)
                if any(
                    indices == {outer_iv, inner_iv} for indices in pair_indices.values()
                ):
                    outputs.add(acc.variable)

        if outputs:
            return MatchResult(
                pattern_name="nbody_pairwise",
                confidence=0.8,
                loop_id=loop.id,
                matched=True,
                # Recognition does not prove disjoint input/output storage or
                # permit reassociation of the inner accumulation.
                is_parallel_safe=False,
                is_vectorizable=False,
                needs_reduction=True,
                reduction_vars=sorted(outputs),
                # MemoryAccessInfo records an update, not its compound operator.
                # Keep the operator unknown instead of inventing a '+' promise.
                reduction_op="",
            )

        return None

    def _check_sort(self, loop: LoopInfo) -> MatchResult | None:
        """Sort pattern: comparison + conditional swap.

        Typical forms:
          1. for i in range(N):
               for j in range(i+1, N):
                 if (a[j] < a[i]) swap(a[i], a[j])

          2. Bubble sort inner loop:
               for i in range(N-1):
                 if (a[i] > a[i+1]) swap(a[i], a[i+1])

          3. Insertion sort shift:
               for j = i-1; j >= 0 && a[j] > key; j--
                 a[j+1] = a[j]

        Key indicators:
        - READ_WRITE on same array (swap)
        - Loop-carried dependence
        - Comparison via if-statement or ternary
        - Bounds depend on outer induction var (i+1)
        """
        if loop.shape not in (LoopShape.ONE_D, LoopShape.TWO_D_IMPERFECT,
                              LoopShape.TWO_D_PERFECT):
            return None

        accesses = self._collect_accesses(loop)

        # Sort indicator: at least one variable with both READ and WRITE (swap)
        # This can be READ_WRITE (from +=) or separate READ + WRITE (from =)
        all_vars = {a.variable for a in accesses}
        read_vars = {
            a.variable for a in accesses
            if a.access_type in (AccessType.READ, AccessType.READ_WRITE)
        }
        write_vars = {
            a.variable for a in accesses
            if a.access_type == AccessType.WRITE
        }
        # A variable is "swapped" if it appears in both read and write sets
        swap_vars = read_vars & write_vars

        if not swap_vars:
            return None

        # Check for loop-carried dependence (typical in sort)
        has_lc = self.dfg.has_loop_carried(loop.id)

        # Check for comparison operation pattern
        source_text = getattr(loop, 'source_text', '') or ''
        # Look for if(a[i] > a[j]) or if(a[i] < a[j]) or if(key < a[j]) etc.
        has_comparison = bool(re.search(
            r'\bif\s*\([^)]*[<>][^)]*\)', source_text
        ))

        # Check offset pattern by ±1 (bubble sort: a[i] > a[i+1])
        has_adjacent_offset = False
        for acc in accesses:
            for iv in [loop.induction_var or ''] + (
                [loop.nested[0].induction_var or ''] if loop.nested else []
            ):
                if not iv:
                    continue
                if self._has_symbol_offset(acc.index_expr, iv, 1) or \
                   self._has_symbol_offset(acc.index_expr, iv, -1):
                    has_adjacent_offset = True
                    break

        # A carried accumulation is not sorting. Require an ordering comparison
        # or adjacent movement as well as a plain store (not merely op=).
        if not has_comparison and not has_adjacent_offset:
            return None

        if (has_lc or has_comparison) and swap_vars:
            confidence = 0.85 if has_comparison else 0.7
            if has_adjacent_offset:
                confidence = min(confidence + 0.1, 1.0)

            return MatchResult(
                pattern_name="sort",
                confidence=confidence,
                loop_id=loop.id,
                matched=True,
                is_parallel_safe=False,
                is_vectorizable=False,
            )

        # Lower-confidence: just adjacent swap
        if has_adjacent_offset and swap_vars:
            return MatchResult(
                pattern_name="sort",
                confidence=0.5,
                loop_id=loop.id,
                matched=True,
                is_parallel_safe=False,
                is_vectorizable=False,
            )

        return None
