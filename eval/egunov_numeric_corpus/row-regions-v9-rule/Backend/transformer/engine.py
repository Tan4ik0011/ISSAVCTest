"""ASTTransformerEngine — тяжёлый AST-based трансформер.

Использует libclang → LoopIRExtractor для анализа структуры циклов,
затем генерирует C++-код на основе AST-понимания (не regex-замен).

Все трансформации применяются к КОПИИ исходного файла.
Оригинал никогда не изменяется.
"""

from __future__ import annotations

import difflib
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..ast.extractor import LoopIRExtractor
from ..ast.ir import LoopInfo, LoopShape
from ..analyzer import setup_clang
from ..verification.runtime_check import RuntimeVerifier, RuntimeVerificationResult

from .interchange import apply_interchange
from .strip_mine import apply_strip_mine
from .peel import apply_peel
from .tile import apply_tile_2d
from .hoist import apply_hoist_pointer
from .fusion import find_fusion_candidates, apply_fusion
from .fission import apply_fission
from .vl_strip_mine import apply_vl_strip_mine, detect_vector_length, simd_bits_from_arch


# ── Result types ───────────────────────────────────────────────────────


@dataclass(slots=True)
class TransformDiff:
    """Одно изменение в результате трансформации."""
    loop_id: str
    transformation: str          # "interchange" | "strip_mine" | "peel" | "tile" | "hoist"
    line: int
    summary: str
    original_fragment: str = ""
    transformed_fragment: str = ""


@dataclass(slots=True)
class TransformResult:
    """Результат применения одного раунда трансформаций."""
    success: bool
    transformed_code: str
    diffs: list[TransformDiff] = field(default_factory=list)
    diff: str = ""                     # unified diff
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    # Верификация
    ast_equivalent: bool | None = None
    dfg_equivalent: bool | None = None
    similarity: float | None = None
    runtime_verification: RuntimeVerificationResult | None = None

    @property
    def has_changes(self) -> bool:
        return len(self.diffs) > 0


# ── Engine ─────────────────────────────────────────────────────────────


class ASTTransformerEngine:
    """Тяжёлый AST-based трансформер циклов.

    Принцип работы:
    1. Парсит исходник через libclang → LoopIR
    2. Анализирует структуру циклов (вложенность, индукторы, паттерны)
    3. Применяет запрошенные трансформации генерацией C++-кода
    4. Верифицирует результат: перепаривает и сравнивает AST/DFG
    5. Возвращает diff и результат верификации

    Все операции — на КОПИИ исходника.
    """

    # Доступные трансформации
    TRANSFORM_INTERCHANGE = "interchange"
    TRANSFORM_STRIP_MINE = "strip_mine"
    TRANSFORM_PEEL = "peel"
    TRANSFORM_TILE = "tile"
    TRANSFORM_HOIST = "hoist"
    TRANSFORM_FUSION = "fusion"
    TRANSFORM_FISSION = "fission"
    TRANSFORM_VL_STRIP = "vl_strip"

    def __init__(self, rules_dir: str | None = None):
        setup_clang()
        self._rules_dir = rules_dir

    def transform_file(
        self,
        source_path: str | Path,
        transformations: list[str] | None = None,
        *,
        output_path: str | Path | None = None,
        strip_mine_factor: int = 64,
        peel_count: int = 4,
        tile_size: int = 32,
        simd_bits: int = 256,
        arch: str | None = None,
        verify: bool = True,
        runtime_verify: bool = False,
    ) -> TransformResult:
        """Применить трансформации к файлу (на копии).

        Args:
            source_path: путь к исходному .cpp файлу
            transformations: список трансформаций (по умолчанию все)
            output_path: куда записать результат (None = не сохранять)
            strip_mine_factor: размер блока для strip-mining
            peel_count: сколько итераций отщипнуть
            tile_size: размер тайла
            simd_bits: SIMD-ширина для VL strip-mining (128/256/512)
            arch: целевая архитектура (sse/avx2/avx512/neon) — переопределяет simd_bits
            verify: выполнять статическую верификацию AST/DFG
            runtime_verify: выполнять runtime-верификацию (компиляция + запуск)

        Returns:
            TransformResult
        """
        source_path = Path(source_path).resolve()
        if not source_path.exists():
            return TransformResult(
                success=False, transformed_code="",
                error=f"Файл не найден: {source_path}"
            )

        # ── 1. Читаем оригинал ────────────────────────────────────────
        original = source_path.read_text(encoding="utf-8")

        # ── 2. Парсим через libclang ──────────────────────────────────
        extractor = LoopIRExtractor(source_path)
        loop_ir = extractor.extract()

        # Определяем SIMD-ширину
        if arch:
            simd_bits = simd_bits_from_arch(arch)
        actual_simd = simd_bits

        if loop_ir is None or not loop_ir.functions:
            return TransformResult(
                success=False, transformed_code=original,
                error="Не удалось извлечь LoopIR (возможно, нет циклов)"
            )

        # ── 3. Определяем, какие трансформации применять ──────────────
        if transformations is None:
            transformations = [
                self.TRANSFORM_INTERCHANGE,
                self.TRANSFORM_STRIP_MINE,
                self.TRANSFORM_PEEL,
                self.TRANSFORM_TILE,
                self.TRANSFORM_HOIST,
                self.TRANSFORM_FUSION,
                self.TRANSFORM_FISSION,
                self.TRANSFORM_VL_STRIP,
            ]

        # ── 4. Применяем трансформации ────────────────────────────────
        current_text = original
        all_diffs: list[TransformDiff] = []
        warnings: list[str] = []

        for func_name, func_ir in loop_ir.functions.items():
            # Fusion и Fission работают на уровне функции, а не одного цикла
            if self.TRANSFORM_FUSION in transformations:
                fusion_diffs = self._do_fusion_all(func_ir, current_text)
                for td in fusion_diffs:
                    if td.original_fragment and td.transformed_fragment:
                        if td.original_fragment in current_text:
                            current_text = current_text.replace(
                                td.original_fragment, td.transformed_fragment, 1,
                            )
                            all_diffs.append(td)

            if self.TRANSFORM_FISSION in transformations:
                fission_diffs = self._do_fission_all(func_ir, current_text)
                for td in fission_diffs:
                    if td.original_fragment and td.transformed_fragment:
                        if td.original_fragment in current_text:
                            current_text = current_text.replace(
                                td.original_fragment, td.transformed_fragment, 1,
                            )
                            all_diffs.append(td)

            # Обычные трансформации по одному циклу
            for loop in func_ir.loops:
                tf_diffs = self._apply_to_loop(
                    loop, func_ir, current_text, transformations,
                    strip_mine_factor, peel_count, tile_size,
                    simd_bits=actual_simd,
                )
                # Применяем изменения к current_text
                for td in tf_diffs:
                    if td.original_fragment and td.transformed_fragment:
                        if td.original_fragment in current_text:
                            current_text = current_text.replace(
                                td.original_fragment,
                                td.transformed_fragment,
                                1,
                            )
                            all_diffs.append(td)
                        else:
                            warnings.append(
                                f"Не удалось найти фрагмент для {td.transformation} "
                                f"в {td.loop_id}"
                            )

        # ── 5. Статическая верификация AST/DFG ────────────────────────
        ast_ok = None
        dfg_ok = None
        similarity = None
        if verify and all_diffs:
            ast_ok, dfg_ok, similarity = self._verify_rewrite(
                source_path, original, current_text
            )

        # ── 6. Runtime верификация (компиляция + запуск) ──────────────
        runtime_vr: RuntimeVerificationResult | None = None
        if runtime_verify and all_diffs and current_text != original:
            try:
                rv = RuntimeVerifier()
                runtime_vr = rv.verify(original, current_text)
            except Exception as exc:
                runtime_vr = RuntimeVerificationResult(
                    could_test=False,
                    explanation=f"Ошибка запуска RuntimeVerifier: {exc}",
                )

        # ── 6. Unified diff ───────────────────────────────────────────
        unified = "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                current_text.splitlines(keepends=True),
                fromfile=str(source_path.name),
                tofile=f"{source_path.name} (transformed)",
            )
        )

        # ── 7. Сохраняем если нужно ───────────────────────────────────
        if output_path:
            Path(output_path).write_text(current_text, encoding="utf-8")

        return TransformResult(
            success=bool(all_diffs) or not warnings,
            transformed_code=current_text,
            diffs=all_diffs,
            diff=unified,
            warnings=warnings,
            ast_equivalent=ast_ok,
            dfg_equivalent=dfg_ok,
            similarity=similarity,
            runtime_verification=runtime_vr,
        )

    def transform_text(
        self,
        source_text: str,
        transformations: list[str] | None = None,
        *,
        strip_mine_factor: int = 64,
        peel_count: int = 4,
        tile_size: int = 32,
    ) -> TransformResult:
        """Применить трансформации к тексту (без файла).

        Использует временный файл для парсинга libclang.
        """
        with tempfile.NamedTemporaryFile(
            mode='w', suffix='.cpp', delete=False, encoding='utf-8'
        ) as f:
            f.write(source_text)
            tmp = Path(f.name)

        try:
            result = self.transform_file(
                tmp, transformations,
                strip_mine_factor=strip_mine_factor,
                peel_count=peel_count,
                tile_size=tile_size,
                verify=False,
            )
            result.transformed_code  # уже есть
            return result
        finally:
            tmp.unlink(missing_ok=True)

    # ── Internal: apply to one loop ────────────────────────────────────

    def _apply_to_loop(
        self,
        loop: LoopInfo,
        func_ir,
        current_text: str,
        transformations: list[str],
        strip_mine_factor: int,
        peel_count: int,
        tile_size: int,
        *,
        simd_bits: int = 256,
    ) -> list[TransformDiff]:
        """Применить трансформации к одному циклу (рекурсивно)."""
        diffs: list[TransformDiff] = []

        for t in transformations:
            td = self._apply_one(loop, func_ir, current_text, t, {
                "strip_mine_factor": strip_mine_factor,
                "peel_count": peel_count,
                "tile_size": tile_size,
                "simd_bits": simd_bits,
            })
            if td:
                diffs.append(td)

        # Рекурсия во вложенные
        for child in loop.nested:
            child_diffs = self._apply_to_loop(
                child, func_ir, current_text, transformations,
                strip_mine_factor, peel_count, tile_size,
                simd_bits=simd_bits,
            )
            diffs.extend(child_diffs)

        return diffs

    def _apply_one(
        self,
        loop: LoopInfo,
        func_ir,
        current_text: str,
        transformation: str,
        params: dict,
    ) -> TransformDiff | None:
        """Применить одну трансформацию к одному циклу."""
        source = loop.source_text
        if not source:
            return None

        if transformation == self.TRANSFORM_INTERCHANGE:
            return self._do_interchange(loop, source)
        elif transformation == self.TRANSFORM_STRIP_MINE:
            return self._do_strip_mine(loop, source, params["strip_mine_factor"])
        elif transformation == self.TRANSFORM_PEEL:
            return self._do_peel(loop, source, params["peel_count"])
        elif transformation == self.TRANSFORM_TILE:
            return self._do_tile(loop, source, params["tile_size"])
        elif transformation == self.TRANSFORM_HOIST:
            return self._do_hoist(loop, source)
        elif transformation == self.TRANSFORM_VL_STRIP:
            return self._do_vl_strip(loop, source, params.get("simd_bits", 256))

        return None

    def _do_interchange(
        self, loop: LoopInfo, source: str
    ) -> TransformDiff | None:
        """Loop interchange для 2D perfect nest."""
        if loop.shape not in (LoopShape.TWO_D_PERFECT, LoopShape.THREE_D_PERFECT):
            return None
        if not loop.nested:
            return None

        inner = loop.nested[0]
        outer_source = source
        inner_source = inner.source_text or ""
        body = self._extract_body_text(inner_source)

        if not body or not inner_source:
            return None

        transformed = apply_interchange(outer_source, inner_source, body)
        return TransformDiff(
            loop_id=loop.id,
            transformation="interchange",
            line=loop.line,
            summary=f"Loop interchange: {loop.induction_var} ↔ {inner.induction_var}",
            original_fragment=source,
            transformed_fragment=transformed,
        )

    def _do_strip_mine(
        self, loop: LoopInfo, source: str, factor: int
    ) -> TransformDiff | None:
        """Strip-mining для 1D цикла."""
        # Только для ONE_D без вложенности (или внешний уровень)
        if loop.nested:
            return None

        iv = loop.induction_var
        lower = loop.lower.expr if loop.lower else "0"
        upper = loop.upper.expr if loop.upper else ""
        step = loop.step
        body = self._extract_body_text(source)
        has_braces = "{" in source

        if not upper or not body:
            return None

        transformed = apply_strip_mine(
            source, iv, lower, upper, step, body,
            factor=factor, has_braces=has_braces,
        )
        return TransformDiff(
            loop_id=loop.id,
            transformation="strip_mine",
            line=loop.line,
            summary=f"Strip-mining: {iv} → block size {factor}",
            original_fragment=source,
            transformed_fragment=transformed,
        )

    def _do_peel(
        self, loop: LoopInfo, source: str, count: int
    ) -> TransformDiff | None:
        """Peeling для 1D цикла."""
        if loop.nested:
            return None

        iv = loop.induction_var
        lower = loop.lower.expr if loop.lower else "0"
        upper = loop.upper.expr if loop.upper else ""
        step = loop.step
        body = self._extract_body_text(source)
        has_braces = "{" in source

        if not upper or not body:
            return None

        transformed = apply_peel(
            source, iv, lower, upper, step, body,
            peel_count=count, has_braces=has_braces,
        )
        return TransformDiff(
            loop_id=loop.id,
            transformation="peel",
            line=loop.line,
            summary=f"Peeling: {count} итераций",
            original_fragment=source,
            transformed_fragment=transformed,
        )

    def _do_tile(
        self, loop: LoopInfo, source: str, ts: int
    ) -> TransformDiff | None:
        """Tiling для 2D perfect nest."""
        if loop.shape not in (LoopShape.TWO_D_PERFECT, LoopShape.THREE_D_PERFECT):
            return None
        if not loop.nested:
            return None

        inner = loop.nested[0]
        body = self._extract_body_text(inner.source_text or "")
        if not body:
            return None

        transformed = apply_tile_2d(
            loop.induction_var,
            loop.lower.expr if loop.lower else "0",
            loop.upper.expr if loop.upper else "",
            loop.step,
            inner.induction_var,
            inner.lower.expr if inner.lower else "0",
            inner.upper.expr if inner.upper else "",
            inner.step,
            body,
            tile_size=ts,
        )
        return TransformDiff(
            loop_id=loop.id,
            transformation="tile",
            line=loop.line,
            summary=f"Tiling 2D: {loop.induction_var},{inner.induction_var} → tile {ts}×{ts}",
            original_fragment=source,
            transformed_fragment=transformed,
        )

    def _do_hoist(
        self, loop: LoopInfo, source: str
    ) -> TransformDiff | None:
        """Hoisting инвариантных вычислений."""
        # Только для вложенных циклов с составным индексом
        if not loop.nested:
            return None
        inner = loop.nested[0]

        # Ищем составные индексы вида array[invariant + iv]
        iv = inner.induction_var
        for acc in inner.memory_accesses:
            idx = acc.index_expr
            if not idx:
                continue
            # Ищем шаблон: invariant + iv или iv + invariant
            if f"+ {iv}" in idx or f"+{iv}" in idx:
                # Извлекаем инвариантную часть
                invariant = self._find_invariant_part(idx, iv)
                if invariant:
                    body = self._extract_body_text(inner.source_text or "")
                    dtype = self._dtype_to_c(acc.dtype)
                    indent = "  "  # 2-level indent
                    transformed = apply_hoist_pointer(
                        inner.source_text or source,
                        iv, acc.variable, invariant, body,
                        dtype=dtype, indent=indent,
                    )
                    return TransformDiff(
                        loop_id=inner.id,
                        transformation="hoist",
                        line=inner.line,
                        summary=f"Hoisting: {acc.variable}[{invariant} + {iv}] → row_{acc.variable}[{iv}]",
                        original_fragment=inner.source_text or source,
                        transformed_fragment=transformed,
                    )

        return None

    @staticmethod
    def _extract_body_text(loop_text: str) -> str:
        """Извлечь тело цикла из его исходного текста."""
        brace_start = loop_text.find("{")
        if brace_start < 0:
            # Без скобок — тело до конца строки
            hdr_end = _find_for_end(loop_text)
            if hdr_end >= 0:
                return loop_text[hdr_end:].strip()
            return loop_text
        # Со скобками
        depth = 0
        body_start = brace_start + 1
        for i in range(brace_start, len(loop_text)):
            if loop_text[i] == "{":
                depth += 1
            elif loop_text[i] == "}":
                depth -= 1
                if depth == 0:
                    return loop_text[body_start:i].strip()
        return loop_text[body_start:].strip()

    @staticmethod
    def _find_invariant_part(index_expr: str, iv: str) -> str | None:
        """Извлечь инвариантную часть из составного индекса.

        Пример: "y * width + j" → "y * width"
                 "j + y * width" → "y * width"
        """
        # Пробуем: invariant + iv
        import re
        m = re.search(r'^(.+?)\s*\+\s*' + re.escape(iv) + r'\s*$', index_expr)
        if m:
            return m.group(1).strip()
        # Пробуем: iv + invariant
        m = re.search(r'^' + re.escape(iv) + r'\s*\+\s*(.+?)\s*$', index_expr)
        if m:
            return m.group(1).strip()
        # Сложный случай: invariant + iv в середине
        # Но это уже требует более глубокого AST-анализа
        return None

    @staticmethod
    def _dtype_to_c(dtype: str) -> str:
        mapping = {
            "double": "double", "float": "float",
            "int": "int", "long": "long",
            "short": "short", "char": "char",
            "int32_t": "int32_t", "int64_t": "int64_t",
        }
        return mapping.get(dtype, "double")

    # ── Fusion / Fission / VL-Strip ──────────────────────────────────

    def _do_fusion_all(
        self, func_ir, current_text: str
    ) -> list[TransformDiff]:
        """Найти все пары для fusion и применить."""
        # Собираем все 1D циклы из функции (плоским списком)
        all_loops: list[LoopInfo] = []
        def _collect(loops):
            for l in loops:
                all_loops.append(l)
                _collect(l.nested)
        _collect(func_ir.loops)

        candidates = find_fusion_candidates(all_loops, current_text)
        diffs: list[TransformDiff] = []

        # Применяем с конца, чтобы не сбивать line numbers
        candidates.sort(key=lambda x: x[0].line, reverse=True)

        for loop1, loop2, body1, body2 in candidates:
            orig1 = loop1.source_text or ""
            orig2 = loop2.source_text or ""
            # Берём полный текст от loop1 до конца loop2
            start_line = loop1.line
            src_lines = current_text.split("\n")
            end_line = start_line + (orig1 + "\n" + orig2).count("\n")
            # Извлекаем фактический фрагмент из current_text (уже мог измениться)
            fragment_lines = src_lines[start_line - 1:end_line]
            original_fragment = "\n".join(fragment_lines)

            indent = _extract_indent(orig1)
            has_braces = "{" in (orig1 + orig2)

            fused = apply_fusion(
                orig1, orig2, body1, body2,
                induction_var=loop1.induction_var,
                has_braces=has_braces,
                indent=indent,
            )
            diffs.append(TransformDiff(
                loop_id=f"{loop1.id}+{loop2.id}",
                transformation="fusion",
                line=loop1.line,
                summary=f"Fusion: {loop1.id} + {loop2.id}",
                original_fragment=original_fragment,
                transformed_fragment=fused,
            ))

        return diffs

    def _do_fission_all(
        self, func_ir, current_text: str
    ) -> list[TransformDiff]:
        """Разделить многострочные 1D циклы."""
        all_loops: list[LoopInfo] = []
        def _collect(loops):
            for l in loops:
                all_loops.append(l)
                _collect(l.nested)
        _collect(func_ir.loops)

        diffs: list[TransformDiff] = []
        for loop in all_loops:
            if loop.nested:
                continue
            src = loop.source_text or ""
            body = self._extract_body_text(src)
            if not body:
                continue
            body_lines = body.split("\n")
            if len(body_lines) < 3:
                continue  # минимум 3 строки тела чтобы fission имел смысл

            td = self._do_fission_one(loop, src)
            if td:
                diffs.append(td)

        return diffs

    def _do_fission_one(
        self, loop: LoopInfo, source: str
    ) -> TransformDiff | None:
        """Разделить один цикл."""
        body = self._extract_body_text(source)
        if not body:
            return None

        indent = _extract_indent(source)
        has_braces = "{" in source

        transformed = apply_fission(
            source,
            loop.induction_var,
            loop.lower.expr if loop.lower else "0",
            loop.upper.expr if loop.upper else "",
            loop.step,
            body,
            has_braces=has_braces,
            indent=indent,
        )

        return TransformDiff(
            loop_id=loop.id,
            transformation="fission",
            line=loop.line,
            summary=f"Fission: {loop.id}",
            original_fragment=source,
            transformed_fragment=transformed,
        )

    def _do_vl_strip(
        self, loop: LoopInfo, source: str, simd_bits: int
    ) -> TransformDiff | None:
        """VL strip-mining с автоопределением размера блока."""
        if loop.nested:
            return None

        dtypes = [acc.dtype for acc in loop.memory_accesses if acc.dtype]
        if not dtypes:
            return None

        iv = loop.induction_var
        lower = loop.lower.expr if loop.lower else "0"
        upper = loop.upper.expr if loop.upper else ""
        step = loop.step
        body = self._extract_body_text(source)
        has_braces = "{" in source

        if not upper or not body:
            return None

        vl = detect_vector_length(dtypes, simd_bits)
        transformed = apply_vl_strip_mine(
            source, iv, lower, upper, step, body, dtypes,
            simd_bits=simd_bits, has_braces=has_braces,
        )

        return TransformDiff(
            loop_id=loop.id,
            transformation="vl_strip",
            line=loop.line,
            summary=f"VL strip-mining: VL={vl} для {set(dtypes)} ({simd_bits}-bit)",
            original_fragment=source,
            transformed_fragment=transformed,
        )

    # ── Verification ──────────────────────────────────────────────────

    def _verify_rewrite(
        self,
        source_path: Path,
        original: str,
        transformed: str,
    ) -> tuple[bool | None, bool | None, float | None]:
        """Проверить эквивалентность AST/DFG."""
        if original == transformed:
            return True, True, 1.0

        try:
            from ..verification.ast_compare import ASTComparator
            from ..verification.dfg_compare import DataFlowComparator
            from ..ast.data_flow import DataFlowAnalyzer

            # Парсим оригинал
            orig_ext = LoopIRExtractor(source_path)
            orig_ir = orig_ext.extract()

            # Парсим transformed через временный файл
            with tempfile.NamedTemporaryFile(
                mode='w', suffix='.cpp', delete=False, encoding='utf-8'
            ) as f:
                f.write(transformed)
                tmp = Path(f.name)

            try:
                # LoopIRExtractor intentionally recovers from parser errors so it
                # can collect partial facts.  A transformed candidate, however,
                # must be syntactically valid before equivalence is considered.
                import clang.cindex

                index = clang.cindex.Index.create()
                translation_unit = index.parse(
                    str(tmp),
                    args=["-x", "c++", "-std=c++17", "-Wno-unknown-pragmas"],
                )
                if any(
                    diagnostic.severity >= clang.cindex.Diagnostic.Error
                    for diagnostic in translation_unit.diagnostics
                ):
                    return False, False, 0.0

                rew_ext = LoopIRExtractor(tmp)
                rew_ir = rew_ext.extract()
            except Exception:
                return None, None, None
            finally:
                tmp.unlink(missing_ok=True)

            if orig_ir is None or rew_ir is None:
                return None, None, None

            ast_ok = True
            dfg_ok = True
            sim = 1.0

            for fname, orig_func in orig_ir.functions.items():
                rew_func = rew_ir.functions.get(fname)
                if rew_func is None:
                    ast_ok = False
                    sim = max(0.0, sim - 0.3)
                    continue

                ast_comp = ASTComparator()
                ast_result = ast_comp.compare(orig_func, rew_func)
                if not ast_result.equivalent:
                    ast_ok = False
                sim = min(sim, ast_result.similarity)

                orig_dfg = DataFlowAnalyzer(orig_func).analyze()
                rew_dfg = DataFlowAnalyzer(rew_func).analyze()
                dfg_comp = DataFlowComparator()
                dfg_result = dfg_comp.compare(orig_dfg, rew_dfg)
                if not dfg_result.equivalent:
                    dfg_ok = False
                sim = min(sim, dfg_result.similarity)

            return ast_ok, dfg_ok, sim

        except Exception:
            return None, None, None


def _find_for_end(text: str) -> int:
    """Найти позицию после ')' закрывающего for(...)."""
    import re
    m = re.search(r'for\s*\(', text)
    if not m:
        return -1
    depth = 0
    for i in range(m.start(), len(text)):
        if text[i] == '(':
            depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _extract_indent(text: str) -> str:
    """Извлечь отступ строки."""
    import re
    m = re.match(r'^(\s*)', text)
    return m.group(1) if m else ""
