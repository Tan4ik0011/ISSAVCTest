"""AnalysisPipeline - pipe on formal model: AST -> DFG -> KB -> Inference -> Verification."""
from __future__ import annotations
import os
import re
import logging
from pathlib import Path
from .ast.extractor import LoopIRExtractor
from .ast.data_flow import DataFlowAnalyzer
from .ast.ir import AccessPatternKind, LoopInfo, LoopShape
from .inference import InferenceEngine
from .inference.fact_base import Fact
from .knowledge_base.loader import load_knowledge_base
from .models import AnalysisIssue, AnalysisResult, AlignmentProperty, HPCMetric
from .optimizer import OptimizerEngine
from .verification.expression_provenance import build_clang_provenance

_RULES_DIR = os.path.join(os.path.dirname(__file__), "knowledge_base", "rules")
logger = logging.getLogger(__name__)


class AnalysisPipeline:
    def __init__(self, rules_dir=None):
        self.kb = load_knowledge_base(rules_dir or _RULES_DIR)
        self.inference = InferenceEngine(self.kb)
        self.optimizer = OptimizerEngine()
        self._llm_enabled = os.getenv("LLM_ENABLED", "0") == "1"

    def analyze(self, source_path, *, annotate=True, mode="annotate",
                collect_fact_report=False, collect_rule_report=False,
                collect_expression_provenance=False, levels: set[int] | None = None):
        source_path = Path(source_path).resolve()
        original_text = source_path.read_text(encoding="utf-8")
        extractor = LoopIRExtractor(source_path)
        loop_ir = extractor.extract()
        if loop_ir is None or not loop_ir.functions:
            r = AnalysisResult()
            r.annotated_code = original_text
            return r

        if levels is None:
            levels = {1, 2, 3, 4, 5, 6, 7}

        # The LLM contour is SIMD-only and receives real baseline
        # auto-vectorization diagnostics.  Compile once per translation unit;
        # individual remarks are scoped to loops below.
        compiler_reports = []
        if self._llm_enabled and (3 in levels or 4 in levels):
            try:
                from .compiler_report import CompilerReportEngine
                compiler_reports = CompilerReportEngine().analyze(original_text)
            except Exception:
                logger.exception("Failed to collect baseline vectorization reports")

        all_i, all_p = [], []
        evidence_packs = {}
        analyzed_loop_count = sum(
            len(func_ir.loop_map) for func_ir in loop_ir.functions.values()
        )
        facts_per_loop: dict[str, list[dict[str, object]]] = {}
        rules_per_loop: dict[str, list[dict[str, object]]] = {}
        for func_name, func_ir in loop_ir.functions.items():
            dfg = DataFlowAnalyzer(func_ir).analyze()
            from .ast.pattern_matcher import PatternMatcher
            pats = PatternMatcher(func_ir, dfg).match_all()
            all_p.extend(pats)
            fb = self._build_fact_base(func_ir, dfg, pats, loop_ir)
            inf_results = self.inference.infer(fb, levels=levels)
            for ir in inf_results:
                all_i.extend(self._result_to_issues(ir, func_ir, original_text))
            if self._llm_enabled and (3 in levels or 4 in levels):
                from .evidence_pack import EvidencePackBuilder
                from .compiler_report import compiler_evidence_for_loop
                builder = EvidencePackBuilder()
                for loop in func_ir.loop_map.values():
                    scoped_roofline = next((
                        fact.attributes
                        for fact in fb.get_all_facts()
                        if fact.fact_type == "roofline_analysis"
                        and fact.attributes.get("loop_id") == loop.id
                    ), None)
                    evidence_packs[loop.id] = builder.build(
                        loop,
                        levels=levels,
                        patterns=pats,
                        rules=inf_results,
                        dependences=dfg.dependences,
                        facts=fb.get_all_facts(),
                        compiler_data=compiler_evidence_for_loop(
                            compiler_reports,
                            start_line=max(1, loop.line),
                            # GCC and Clang attach loop-vectorizer remarks to
                            # the loop header.  Header-only scoping prevents a
                            # nested/adjacent loop's diagnostics from leaking
                            # into this loop's EvidencePack.
                            end_line=max(1, loop.line),
                        ),
                        roofline_data=scoped_roofline,
                    )
            # Collect fact/rule data when CLI flags are set
            if collect_fact_report or collect_rule_report:
                fbl, rbl = self._build_fact_and_rule_report(
                    loop_ir, func_ir, dfg, pats, inf_results, source_path
                )
                if collect_fact_report:
                    facts_per_loop.update(fbl)
                if collect_rule_report:
                    rules_per_loop.update(rbl)

        all_m = self._extract_metrics(loop_ir) if 6 in levels else []
        all_a = self._extract_alignment_properties(loop_ir) if 7 in levels else []
        # Сохраняем порядок от inference engine (по приоритету правил)
        # для каждой строки. sorted() стабилен — сохраняет исходный порядок.
        si = [item for item in self._deduplicate(all_i) if item is not None]
        si.sort(key=lambda x: x.line)
        self._last_llm_runs = []
        llm = (
            self._run_llm(
                original_text, si, all_p, levels,
                evidence_packs=evidence_packs,
            )
            if self._llm_enabled and (3 in levels or 4 in levels)
            else []
        )
        llm_runs = list(getattr(self, "_last_llm_runs", []))

        if mode == "rewrite":
            ac, d = self.optimizer.rewrite(original_text, si)
        elif mode == "rewrite_all":
            ac, d = self.optimizer.rewrite(original_text, si, apply_unsafe=True)
        else:
            ac, d = self.optimizer.annotate(original_text, si, enabled=annotate)

        # ── Rewrite verification (Item 7) ──────────────────────────────────
        verification = self._verify_rewrite(original_text, ac, source_path)
        expression_provenance = (
            self._collect_expression_provenance(original_text, loop_ir)
            if collect_expression_provenance else None
        )

        return AnalysisResult(issues=si, llm_suggestions=llm, metrics=all_m,
                              alignment_properties=all_a,
                              annotated_code=ac, diff=d,
                              verification=verification,
                              facts_per_loop=facts_per_loop,
                              rules_per_loop=rules_per_loop,
                              analyzed_loop_count=analyzed_loop_count,
                              llm_runs=llm_runs,
                              expression_provenance=expression_provenance)

    def _collect_expression_provenance(self, source, loop_ir):
        """Collect optional native evidence without invalidating static analysis."""
        reports = {}
        for function_name, function_ir in loop_ir.functions.items():
            if not function_ir.loops:
                continue
            try:
                reports[function_name] = build_clang_provenance(source, function_name)
            except Exception as exc:
                logger.exception("Expression provenance failed for %s", function_name)
                reports[function_name] = {
                    "compiler": "Clang",
                    "function": function_name,
                    "status": "unknown",
                    "reason": "native_provenance_unavailable",
                    "detail": str(exc),
                    "effects": [],
                    "attributions": [],
                    "scope": "No native evidence or speedup claim",
                }
        statuses = {report["status"] for report in reports.values()}
        status = (
            "completed" if statuses == {"completed"}
            else "partial" if "completed" in statuses else "unknown"
        )
        return {
            "compiler": "Clang",
            "status": status,
            "functions": reports,
            "scope": (
                "Opt-in source -> optimized LLVM IR -> hashed ELF object evidence; "
                "correctness and measured speedup are separate"
            ),
        }

    def _verify_rewrite(
        self, original_text, rewritten_text, source_path, *, helper_definitions="",
    ):
        """Verify that the rewrite preserves semantics via AST/DFG diff."""
        from .models import VerificationResult, VerificationDiff
        try:
            import tempfile
            from pathlib import Path

            # If no changes, skip expensive re-parsing
            if original_text == rewritten_text:
                return VerificationResult(
                    ast_equivalent=True, dfg_equivalent=True,
                    similarity=1.0, runtime_passed=None,
                    explanation="Код не изменился — верификация не требуется",
                )

            # Parse rewritten code
            with tempfile.NamedTemporaryFile(
                mode='w', suffix='.cpp', delete=False, encoding='utf-8'
            ) as f:
                f.write(rewritten_text)
                tmp = Path(f.name)

            try:
                from .ast.extractor import LoopIRExtractor
                from .ast.data_flow import DataFlowAnalyzer
                from .verification.ast_compare import ASTComparator
                from .verification.dfg_compare import DataFlowComparator
                from .verification.split_simd import split_compiler_evidence

                # Original LoopIR
                orig_ext = LoopIRExtractor(source_path)
                orig_ir = orig_ext.extract()

                # Rewritten LoopIR
                rew_ext = LoopIRExtractor(tmp)
                rew_ir = rew_ext.extract()

                if orig_ir is None or rew_ir is None:
                    return VerificationResult(
                        ast_equivalent=False, dfg_equivalent=False,
                        similarity=0.0, runtime_passed=None,
                        explanation="Не удалось извлечь LoopIR из переписанного кода",
                    )

                all_diffs = []
                split_matches = []
                ast_equivalent = True
                dfg_equivalent = True
                max_similarity = 1.0

                # Compare each function
                for fname, orig_func in orig_ir.functions.items():
                    rew_func = rew_ir.functions.get(fname)
                    if rew_func is None:
                        all_diffs.append(VerificationDiff(
                            path=fname, property_name="exists",
                            original_value=fname,
                            optimized_value="(удалена)",
                            severity="error",
                            explanation="Функция удалена при rewrite",
                        ))
                        ast_equivalent = False
                        max_similarity = max(0.0, max_similarity - 0.3)
                        continue

                    # AST comparison
                    ast_comp = ASTComparator()
                    ast_result = ast_comp.compare(
                        orig_func, rew_func, helper_definitions=helper_definitions,
                    )
                    split_matches.extend((fname, match) for match in ast_result.loop_splits)
                    if not ast_result.equivalent:
                        ast_equivalent = False
                    for d in ast_result.diffs:
                        all_diffs.append(VerificationDiff(
                            path=d.path, property_name=d.property_name,
                            original_value=d.original_value,
                            optimized_value=d.optimized_value,
                            severity=d.severity,
                            explanation=d.explanation,
                        ))
                    max_similarity = min(max_similarity, ast_result.similarity)

                    # DFG comparison
                    orig_dfg = DataFlowAnalyzer(orig_func).analyze()
                    rew_dfg = DataFlowAnalyzer(rew_func).analyze()
                    dfg_comp = DataFlowComparator()
                    dfg_result = dfg_comp.compare(orig_dfg, rew_dfg)
                    if not dfg_result.equivalent:
                        dfg_equivalent = False
                    for d in dfg_result.diffs:
                        all_diffs.append(VerificationDiff(
                            path=d.path, property_name=d.property_name,
                            original_value=d.original_value,
                            optimized_value=d.optimized_value,
                            severity=d.severity,
                            explanation=d.explanation,
                        ))
                    max_similarity = min(max_similarity, dfg_result.similarity)

                return VerificationResult(
                    ast_equivalent=ast_equivalent,
                    dfg_equivalent=dfg_equivalent,
                    diffs=tuple(all_diffs),
                    loop_splits=tuple(split_compiler_evidence(
                        split_matches, original_text, rewritten_text, orig_ir, rew_ir,
                    )),
                    similarity=max_similarity,
                    runtime_passed=None,
                    explanation=self._build_verification_summary(
                        ast_equivalent, dfg_equivalent, len(all_diffs), max_similarity
                    ),
                )
            finally:
                tmp.unlink(missing_ok=True)
        except Exception as exc:
            return VerificationResult(
                ast_equivalent=False, dfg_equivalent=False,
                similarity=0.0, runtime_passed=None,
                explanation=f"Ошибка верификации: {exc}",
            )

    def _build_fact_and_rule_report(self, loop_ir, func_ir, dfg, patterns, all_inference_results, source_path):
        """Populate facts_per_loop and rules_per_loop for the debug CLI."""
        fb = self._build_fact_base(func_ir, dfg, patterns, loop_ir)

        # Facts per loop
        facts_by_loop: dict[str, list[dict[str, object]]] = {}
        for fact_name, fact_list in fb._facts.items():
            for fact in fact_list:
                lid = fact.attributes.get("loop_id", "__global__")
                facts_by_loop.setdefault(lid, []).append({
                    "fact": fact.fact_type,
                    "attributes": {k: str(v) for k, v in fact.attributes.items()},
                    "source": fact.source,
                    "confidence": fact.confidence,
                })

        # Rules per loop
        rules_by_loop: dict[str, list[dict[str, object]]] = {}
        for ir in all_inference_results:
            lid = ir.loop_id or "__global__"
            rules_by_loop.setdefault(lid, []).append({
                "rule_id": ir.rule_id,
                "action": ir.action_type,
                "confidence": ir.confidence,
                "summary": ir.summary,
            })

        # Also capture ALL rules (including non-matching) by re-running inference with debug
        try:
            from .knowledge_base.loader import load_knowledge_base
            from .inference.fact_base import FactBase
            kb = load_knowledge_base()
            all_rule_ids = {r.id for r in kb.rules}
            fired_rule_ids = {ir.rule_id for ir in all_inference_results}
            for lid in facts_by_loop:
                for rid in sorted(all_rule_ids):
                    if rid not in fired_rule_ids:
                        rules_by_loop.setdefault(lid, []).append({
                            "rule_id": rid,
                            "action": "did_not_fire",
                            "confidence": 0.0,
                            "summary": "",
                        })
        except Exception:
            pass

        return facts_by_loop, rules_by_loop

    @staticmethod
    def _build_verification_summary(ast_ok, dfg_ok, n_diffs, similarity):
        if ast_ok and dfg_ok:
            return "AST и DFG совпадают; корректность исполнения ещё не проверена"
        parts = []
        if not ast_ok:
            parts.append("AST изменился")
        if not dfg_ok:
            parts.append("DFG изменился")
        return f"⚠ {' + '.join(parts)} ({n_diffs} различий, similarity={similarity:.2f})"

    def _build_fact_base(self, func_ir, dfg, patterns, loop_ir):
        from .inference.fact_base import FactBase
        fb = FactBase()
        source_text = getattr(loop_ir, 'source_text', '')
        for region in getattr(func_ir, "memory_regions", {}).values():
            fb.add_fact(Fact("memory_region", {
                "name": region.name,
                "kind": region.kind.value,
                "dtype": region.dtype,
                "is_pointer": region.is_pointer,
                "is_restrict": region.is_restrict,
                "is_const": region.is_const,
                "is_volatile": region.is_volatile,
                "extent": region.extent_expr,
                "element_size": region.element_size,
            }, source="extractor"))
        for loop in func_ir.loops:
            self._add_loop_facts(fb, loop, func_ir, source_text, dfg)
        for p in patterns:
            if p.matched:
                fb.add_fact(Fact("has_pattern", {"pattern": p.pattern_name, "loop_id": p.loop_id}, p.confidence, "matcher"))
                if p.needs_reduction and p.reduction_vars:
                    fb.add_fact(Fact("has_reduction", {
                        "var": p.reduction_vars[0], "vars": p.reduction_vars,
                        "op": p.reduction_op, "loop_id": p.loop_id,
                    }, p.confidence, "pattern_matcher"))
        fb.add_fact(Fact("no_pointer_swap" if not (hasattr(dfg, "has_pointer_swap") and dfg.has_pointer_swap) else "has_pointer_swap", {}, source="data_flow"))
        lc = hasattr(dfg, "has_loop_carried") and dfg.has_loop_carried()

        # Dependence distance facts — per-loop через source_loop_id
        if hasattr(dfg, 'dependences'):
            # Группируем loop-carried зависимости по loop_id
            # Пропускаем POINTER_SWAP (обрабатывается отдельно, без loop_id)
            loop_max_dist: dict[str, int] = {}
            for dep in dfg.dependences:
                if not dep.source_loop_id:
                    continue  # POINTER_SWAP и др. без привязки к циклу
                if getattr(getattr(dep, "kind", None), "name", "") == "REDUCTION":
                    continue
                if dep.is_loop_carried and dep.distance > loop_max_dist.get(dep.source_loop_id, 0):
                    loop_max_dist[dep.source_loop_id] = dep.distance
            global_max_dist = max(loop_max_dist.values()) if loop_max_dist else 0

            for lid, max_dist in loop_max_dist.items():
                if max_dist == 1:
                    fb.add_fact(Fact("has_recurrence", {"max_distance": 1, "loop_id": lid}, source="data_flow"))
                elif max_dist >= 2:
                    fb.add_fact(Fact("has_unrollable_dep", {
                        "max_distance": max_dist, "suggested_unroll": max_dist, "loop_id": lid,
                    }, source="data_flow"))

            # POINTER_SWAP: создаёт рекуррентность для внешнего цикла
            # (если нет уже per-loop has_recurrence от других зависимостей)
            if hasattr(dfg, "has_pointer_swap") and dfg.has_pointer_swap:
                a_var, b_var, tmp_var = dfg.swap_variables
                # Проверка на ложные срабатывания (литералы вроде '0' не считаем)
                if a_var and not a_var.isdigit() and tmp_var and not tmp_var.isdigit():
                    rec_loops = set(lid for lid, d in loop_max_dist.items() if d == 1)
                    for loop in func_ir.loops:
                        if loop.parent_id is None and loop.id not in rec_loops:
                            fb.add_fact(Fact("has_recurrence", {
                                "max_distance": 1, "loop_id": loop.id,
                            }, source="data_flow"))
                            break

            if not lc:
                fb.add_fact(Fact("has_independent_access", {}, source="data_flow"))

        # AoS → SoA facts
        aos_list = getattr(func_ir, 'aos_accesses', [])
        if aos_list:
            # Группируем по struct_name
            aos_by_struct: dict[str, list] = {}
            for aos in aos_list:
                key = aos.struct_name
                aos_by_struct.setdefault(key, []).append(aos)
            for sname, entries in aos_by_struct.items():
                fields = list(set(e.field_name for e in entries))
                array_names = list(set(e.array_name for e in entries))
                sizes = [e.struct_size for e in entries if e.struct_size is not None]
                avg_size = sum(sizes) // len(sizes) if sizes else 0
                # Определяем, в каких циклах есть AoS-доступы
                # AoS-доступы записаны как {array}.{field}[index] в loop.memory_accesses
                aos_var_prefixes = tuple(f"{arr}." for arr in array_names)
                aos_loop_ids: set[str] = set()
                for loop in func_ir.loops:
                    for acc in loop.memory_accesses:
                        if aos_var_prefixes and acc.variable.startswith(aos_var_prefixes):
                            aos_loop_ids.add(loop.id)
                if not aos_loop_ids:
                    aos_loop_ids = {loop.id for loop in func_ir.loops}
                for lid in aos_loop_ids:
                    fb.add_fact(Fact("has_aos_access", {
                        "struct_name": sname,
                        "fields": fields,
                        "array_name": ", ".join(array_names),
                        "struct_size": avg_size,
                        "loop_id": lid,
                    }, source="extractor"))
        if loop_ir.has_restrict: fb.add_fact(Fact("has_restrict", {}, source="extractor"))
        if loop_ir.has_assume_aligned:
            fb.add_fact(Fact("has_assume_aligned", {}, source="extractor"))
            # Для каждого выровненного указателя добавляем факт aligned_pointer
            for ptr_name, align_bytes in getattr(func_ir, 'aligned_pointers', {}).items():
                fb.add_fact(Fact("aligned_pointer", {
                    "pointer": ptr_name, "alignment": align_bytes,
                }, source="extractor"))
        if not loop_ir.has_alignas and not loop_ir.has_assume_aligned:
            fb.add_fact(Fact("no_alignment", {}, source="extractor"))

        # Проверяем невыровненные доступы: если переменная используется в цикле, но нет явного выравнивания
        aptrs = getattr(func_ir, 'aligned_pointers', {})
        for loop in func_ir.loops:
            for acc in loop.memory_accesses:
                var = acc.variable
                has_align = var in aptrs
                has_assume = hasattr(loop_ir, 'has_assume_aligned') and loop_ir.has_assume_aligned
                # Если нет явного alignas/assume_aligned/aligned_alloc — потенциально невыровненно
                if not has_align and not has_assume and not loop_ir.has_alignas:
                    fb.add_fact(Fact("misaligned_access", {
                        "variable": var, "loop_id": loop.id,
                    }, source="extractor"))

        # — Call graph facts (пункт 1) —
        try:
            from .ast.call_graph import build_call_graph, call_graph_to_facts
            cg = build_call_graph(loop_ir)
            for cgf in call_graph_to_facts(cg):
                fb.add_fact(Fact(
                    cgf["fact"],
                    cgf.get("attributes", {}),
                    cgf.get("confidence", 0.8),
                    cgf.get("source", "call_graph"),
                ))
        except Exception:
            pass  # call graph is optional; don't crash the pipeline

        return fb

    def _add_loop_facts(self, fb, loop, func_ir=None, source_text="", dfg=None):
        if not isinstance(loop, LoopInfo): return
        fb.add_fact(Fact("loop_exists", {"loop_id": loop.id, "induction_var": loop.induction_var,
            "shape": loop.shape.name.lower() if loop.shape else "unknown", "line": loop.line}, source="extractor"))
        if dfg is not None and hasattr(dfg, "has_loop_carried"):
            if dfg.has_loop_carried(loop.id):
                fb.add_fact(Fact("has_loop_carried_dependence", {
                    "loop_id": loop.id,
                }, source="data_flow"))
            else:
                fb.add_fact(Fact("no_loop_carried_dependence", {
                    "loop_id": loop.id,
                }, source="data_flow"))
                fb.add_fact(Fact("has_independent_access", {
                    "loop_id": loop.id,
                }, source="data_flow"))
            for update in getattr(dfg, "scalar_reductions", {}).get(loop.id, []):
                fb.add_fact(Fact("has_verified_scalar_reduction", {
                    "loop_id": loop.id,
                    "var": update.target,
                    "op": update.reduction_op,
                }, source="data_flow"))
            for update in getattr(dfg, "scalar_recurrences", {}).get(loop.id, []):
                fb.add_fact(Fact("has_scalar_recurrence", {
                    "loop_id": loop.id,
                    "var": update.target,
                    "reason": update.blocking_reason,
                }, source="data_flow"))
        # AST control-flow facts collected by LoopIRExtractor.
        if loop.has_branching or loop.has_conditional_operator:
            fb.add_fact(Fact("has_branching", {
                "loop_id": loop.id,
            }, source="extractor"))
        if loop.has_early_exit:
            fb.add_fact(Fact("has_early_exit", {
                "loop_id": loop.id,
            }, source="extractor"))
        # Детекция volatile-доступов — volatile блокирует переупорядочивание
        if any(acc.is_volatile for acc in loop.memory_accesses):
            fb.add_fact(Fact("has_volatile_access", {
                "loop_id": loop.id,
            }, source="extractor"))
        # Детекция существующих прагм перед циклом — не дублировать
        if loop.existing_pragma:
            fb.add_fact(Fact("has_existing_pragma", {
                "loop_id": loop.id,
                "pragma_text": loop.existing_pragma,
            }, source="extractor"))
        # Opaque function calls are collected from CALL_EXPR nodes.
        if loop.function_calls:
            fb.add_fact(Fact("has_func_call", {
                "loop_id": loop.id,
                "calls": list(loop.function_calls),
            }, source="extractor"))
        # Детекция непрямых индексов (gather/scatter): a[b[i]]
        for acc in loop.memory_accesses:
            fb.add_fact(Fact("memory_access_region", {
                "loop_id": loop.id,
                "variable": acc.variable,
                "region": getattr(acc, "memory_region", "") or acc.variable,
                "kind": getattr(getattr(acc, "region_kind", None), "value", "unknown"),
                "access_type": acc.access_type.name,
                "element_offset": getattr(acc, "element_offset", "") or acc.index_expr,
                "offset_range": getattr(acc, "offset_range", None),
                "byte_offset_range": getattr(acc, "byte_offset_range", None),
            }, source="extractor"))
            if (
                getattr(acc, "has_indirect_index", False)
                or acc.pattern in (AccessPatternKind.GATHER, AccessPatternKind.SCATTER)
            ):
                fb.add_fact(Fact("has_indirect_index", {
                    "loop_id": loop.id,
                    "variable": acc.variable,
                    "index_expr": acc.index_expr,
                    "normalized_index": getattr(acc, "normalized_index", ""),
                }, source="extractor"))
                break
        # Детекция неаффинных индексов: %, /, ^, calls или indirect — неизвестное отображение
        for acc in loop.memory_accesses:
            if (
                getattr(acc, "has_non_affine_index", False)
                or any(op in {"%", "/", "^"} for op in acc.index_operators)
            ):
                fb.add_fact(Fact("has_non_affine_index", {
                    "loop_id": loop.id,
                    "variable": acc.variable,
                    "index_expr": acc.index_expr,
                    "normalized_index": getattr(acc, "normalized_index", ""),
                }, source="extractor"))
                break
        if loop.shape in (LoopShape.TWO_D_PERFECT, LoopShape.TWO_D_IMPERFECT):
            fb.add_fact(Fact("has_2d_loop", {"loop_id": loop.id}, source="extractor"))
        if loop.step > 1 and loop.depth() == 1:
            fb.add_fact(Fact("has_outer_stride", {"stride": loop.step}, source="extractor"))
        if loop.is_tiled:
            fb.add_fact(Fact("is_tiled", {"loop_id": loop.id,
                "tile_size": loop.tile_size or loop.step}, source="extractor"))
        # Шаг итерации внутри блока
        if loop.inner_step is not None:
            fb.add_fact(Fact("has_inner_step", {
                "loop_id": loop.id,
                "step": loop.inner_step,
            }, source="extractor"))
        # Смещение первого блока
        if loop.first_block_offset is not None:
            fb.add_fact(Fact("has_first_block_offset", {
                "loop_id": loop.id,
                "offset": loop.first_block_offset,
            }, source="extractor"))
        # Для каждого доступа: факт о выравнивании
        aptrs = getattr(func_ir, 'aligned_pointers', {}) if func_ir else {}
        for acc in loop.memory_accesses:
            if acc.alignment:
                base_align = aptrs.get(acc.variable, acc.alignment)
                effective = base_align
                ld = acc.leading_dim
                if ld:
                    try:
                        ld_val = int(ld) if ld.isdigit() else None
                    except (ValueError, AttributeError):
                        ld_val = None
                    if ld_val:
                        effective = ld_val * acc.alignment
                fb.add_fact(Fact("memory_alignment", {
                    "variable": acc.variable, "alignment": acc.alignment,
                    "base_alignment": base_align, "effective_alignment": effective,
                    "leading_dim": ld or "",
                    "access_type": acc.access_type.name,
                }, source="extractor"))
            # Выравнивание первого элемента
            if acc.first_element_offset is not None:
                fb.add_fact(Fact("has_first_element_alignment", {
                    "variable": acc.variable,
                    "alignment": acc.alignment,
                    "offset": acc.first_element_offset,
                    "loop_id": loop.id,
                }, source="extractor"))

        # Агрегированные факты выравнивания для цикла
        offsets = [a.first_element_offset for a in loop.memory_accesses
                   if a.first_element_offset is not None]
        if offsets:
            # aligned_access — только если offset=0 И переменная в aligned_pointers
            aligned_vars = []
            for a in loop.memory_accesses:
                if a.first_element_offset is not None and a.first_element_offset == 0:
                    if aptrs.get(a.variable):
                        aligned_vars.append(a.variable)
            if aligned_vars and all(
                a.first_element_offset == 0
                for a in loop.memory_accesses
                if a.first_element_offset is not None
            ):
                # Собираем выравнивание для каждой переменной
                align_info = {}
                for var in aligned_vars:
                    align_info[var] = aptrs.get(var, 64)
                fb.add_fact(Fact("has_aligned_access", {
                    "loop_id": loop.id,
                    "variables": aligned_vars,
                    "alignments": align_info,
                }, source="extractor"))
            mis_vars = [a.variable for a in loop.memory_accesses
                        if a.first_element_offset is not None
                        and a.first_element_offset > 0]
            if mis_vars:
                fb.add_fact(Fact("has_misaligned_access", {
                    "loop_id": loop.id,
                    "variables": mis_vars,
                }, source="extractor"))

        # Рабочий набор в кэше для tiled-цикла
        if loop.is_tiled:
            ts = loop.tile_size or loop.step
            td = max(loop.tile_dims, 1)
            var_sizes: dict[str, int] = {}
            self._collect_element_sizes(loop, var_sizes)
            if var_sizes:
                # Для 2D/3D tiling: TS^dims * sum(element_sizes)
                total_bytes = (ts ** td) * sum(var_sizes.values())
                l1_limit, l2_limit = 32768, 262144  # 32KB, 256KB
                if total_bytes > l1_limit:
                    fb.add_fact(Fact("tile_footprint_warning", {
                        "loop_id": loop.id,
                        "tile_size": ts,
                        "total_bytes": total_bytes,
                        "level": "L2" if total_bytes > l2_limit else "L1",
                        "num_arrays": len(var_sizes),
                    }, source="extractor"))
                    if total_bytes > l2_limit:
                        fb.add_fact(Fact("tile_footprint_critical", {
                            "loop_id": loop.id,
                            "tile_size": ts,
                            "total_bytes": total_bytes,
                        }, source="extractor"))

        # Pointer-chasing stride: ptr += K внутри тела цикла
        if loop.stride_accesses:
            for ptr_var, stride in loop.stride_accesses.items():
                fb.add_fact(Fact("has_stride_access", {
                    "loop_id": loop.id,
                    "variable": ptr_var,
                    "stride": stride,
                }, source="extractor"))

        # Выравнивание ведущей размерности
        seen_ld: dict[str, tuple[str, int | None, int]] = {}
        for acc in loop.memory_accesses:
            if acc.leading_dim and acc.alignment:
                ld_val = None
                try:
                    ld_val = int(acc.leading_dim) if acc.leading_dim.isdigit() else None
                except (ValueError, AttributeError):
                    pass
                elem_size = {"double": 8, "float": 4, "int": 4,
                             "long": 8, "short": 2, "char": 1}.get(acc.dtype, 8)
                row_stride = (ld_val * elem_size) if ld_val is not None else None
                # Проверяем только если уже не проверили для этой переменной
                if acc.variable not in seen_ld:
                    seen_ld[acc.variable] = (acc.leading_dim, row_stride, elem_size)

        for var, (ld, row_stride, elem_size) in sorted(seen_ld.items()):
            if row_stride is not None and row_stride % 64 != 0:
                padded_dim = ((row_stride + 63) // 64) * (64 // elem_size)
                fb.add_fact(Fact("has_leading_dim_misalignment", {
                    "loop_id": loop.id,
                    "variable": var,
                    "leading_dim": ld,
                    "row_stride": row_stride,
                    "element_size": elem_size,
                    "padded_leading_dim": padded_dim,
                }, source="extractor"))
            elif row_stride is None:
                # Переменная ведущая размерность — не можем проверить выравнивание,
                # но флагом помечаем как потенциально проблемную (для ALI03)
                fb.add_fact(Fact("has_unknown_leading_dim", {
                    "loop_id": loop.id,
                    "variable": var,
                    "leading_dim": ld,
                    "element_size": elem_size,
                }, source="extractor"))

        # ── Loop interchange diagnostic (Item 5) ──────────────────────
        # Для 2D perfect nest: если внутренний или внешний индуктор участвует в
        # умножении в индексном выражении → страйд не 1 → рекомендовать interchange
        if loop.shape in (LoopShape.TWO_D_PERFECT, LoopShape.THREE_D_PERFECT):
            for inner in loop.nested:
                iv = inner.induction_var
                outer_iv = loop.induction_var
                for acc in inner.memory_accesses:
                    iv_mul = re.search(
                        rf'\b{re.escape(iv)}\b\s*\*', acc.index_expr
                    ) or re.search(
                        rf'\*\s*\b{re.escape(iv)}\b', acc.index_expr
                    )
                    if not iv_mul and outer_iv:
                        # Также проверяем внешний индуктор: b[j*N+i] — j умножается, i нет
                        iv_mul = re.search(
                            rf'\b{re.escape(outer_iv)}\b\s*\*', acc.index_expr
                        ) or re.search(
                            rf'\*\s*\b{re.escape(outer_iv)}\b', acc.index_expr
                        )
                    if iv_mul:
                        fb.add_fact(Fact("non_unit_stride_inner", {
                            "loop_id": inner.id,
                            "outer_loop_id": loop.id,
                            "variable": acc.variable,
                            "index_expr": acc.index_expr,
                            "inner_iv": iv,
                        }, source="extractor"))
                        break

        # ── Alignment Score (Item 6) ──────────────────────────────────
        # Собираем 5 признаков: first_element_offset, tile_size,
        # inner_step, first_block_offset, leading_dim.
        # Для каждого признака: 1 = хорошо (выровнено), 0 = плохо
        score = 0
        details = []

        # 1) first_element_offset: все доступы offset=0 или None
        offsets = [a.first_element_offset for a in loop.memory_accesses
                   if a.first_element_offset is not None]
        feo_ok = all(o == 0 for o in offsets) if offsets else True
        if feo_ok:
            score += 1
        else:
            details.append("first_element_offset>0")
        details.append("feo_ok" if feo_ok else "feo_bad")

        # 2) tile_size: не превышает L1 или не tiled
        ts_ok = True
        if loop.is_tiled:
            ts = loop.tile_size or loop.step
            var_sz: dict[str, int] = {}
            self._collect_element_sizes(loop, var_sz)
            total = ts * sum(var_sz.values()) if var_sz else 0
            ts_ok = total <= 32768  # L1
        if ts_ok:
            score += 1
        else:
            details.append("tile_exceeds_L1")
        details.append("ts_ok" if ts_ok else "ts_bad")

        # 3) inner_step: шаг внутри блока — предпочтительно 1
        istep_ok = loop.inner_step is None or loop.inner_step == 1
        if istep_ok:
            score += 1
        else:
            details.append("inner_step>1")
        details.append("istep_ok" if istep_ok else "istep_bad")

        # 4) first_block_offset: 0 или None
        fbo_ok = loop.first_block_offset is None or loop.first_block_offset == 0
        if fbo_ok:
            score += 1
        else:
            details.append("first_block_offset>0")
        details.append("fbo_ok" if fbo_ok else "fbo_bad")

        # 5) leading_dim: row_stride кратен 64 (только для числовых ld)
        ld_ok = True
        _has_ld_bad = False
        for _acc in loop.memory_accesses:
            if _acc.leading_dim and _acc.alignment:
                _ldv = None
                try:
                    _ldv = int(_acc.leading_dim) if _acc.leading_dim.isdigit() else None
                except (ValueError, AttributeError):
                    pass
                if _ldv is not None:
                    _es = {"double": 8, "float": 4, "int": 4,
                           "long": 8, "short": 2, "char": 1}.get(_acc.dtype, 8)
                    if (_ldv * _es) % 64 != 0:
                        ld_ok = False
                        _has_ld_bad = True
        if ld_ok:
            score += 1
        else:
            details.append("leading_dim_misaligned")
        details.append("ld_ok" if ld_ok else "ld_bad")

        status = "green" if score == 5 else ("yellow" if score >= 3 else "red")
        fb.add_fact(Fact("alignment_score", {
            "loop_id": loop.id,
            "score": score,
            "max": 5,
            "status": status,
            "details": details,
        }, source="extractor"))

        for c in loop.nested: self._add_loop_facts(fb, c, func_ir, source_text, dfg)

    @staticmethod
    def _collect_element_sizes(loop, var_sizes: dict[str, int]) -> None:
        """Собрать размер элемента для каждой уникальной переменной в цикле."""
        for acc in loop.memory_accesses:
            if acc.variable not in var_sizes:
                sz = {"double": 8, "float": 4, "int": 4,
                      "long": 8, "short": 2, "char": 1}.get(acc.dtype, 8)
                var_sizes[acc.variable] = sz
        for child in loop.nested:
            AnalysisPipeline._collect_element_sizes(child, var_sizes)

    def _result_to_issues(self, ir, func_ir, original_text):
        from .inference.engine import InferenceResult
        if not isinstance(ir, InferenceResult): return []
        line = 1
        loop_source = ""
        indentation = ""
        loop_info = None
        if ir.loop_id:
            lo = func_ir.loop_map.get(ir.loop_id)
            if lo:
                line = lo.line
                loop_source = lo.source_text
                loop_info = lo
                # Извлекаем отступ из исходного текста
                lines = original_text.splitlines()
                if 0 < line <= len(lines):
                    raw = lines[line - 1]
                    indentation = raw[:len(raw) - len(raw.lstrip())]
        rname = ir.reasoning_chain[0].rule_name if ir.reasoning_chain else ""
        aptrs = getattr(func_ir, 'aligned_pointers', {}) if func_ir else {}
        if ir.action_type == "add_pragma":
            p = self._render_pragma(ir.action_params, loop_info, aptrs)
            if p:
                # original_fragment должен включать отступ, иначе optimizer.replace
                # добавит отступ поверх существующего → "#pragma" получит двойной отступ
                orig = indentation + loop_source.lstrip() if loop_source else loop_source
                indented_loop = indentation + loop_source.lstrip() if loop_source else ""
                suggested = indentation + p + "\n" + indented_loop if loop_source else indentation + p
                # Vectorization/parallelization pragmas are promises to the
                # compiler, not semantics-neutral edits.  Without runtime
                # verification they must stay review-only: a missed alias can
                # turn e.g. ``omp simd`` into a wrong-code transformation.
                return [AnalysisIssue(line=line, category_id=ir.rule_id, title=rname, detail=ir.summary,
                                      severity="LOW", recommendation=p, fix_type="pragma", auto_safe=False,
                                      original_fragment=orig, suggested_rewrite=suggested if loop_source else None)]
        elif ir.action_type == "add_annotation":
            msg = ir.action_params.get("message", ir.summary)
            msg = self._substitute_template_vars(msg, loop_info)

            # Собираем атрибуты из matched_facts для построения детального сообщения
            fact_attrs: dict[str, object] = {}
            if ir.reasoning_chain:
                for step in ir.reasoning_chain:
                    for f in step.matched_facts:
                        fact_attrs.update(f.attributes)

            # Строим детальное сообщение для известных правил
            if ir.rule_id == "LOOP_CACHE01":
                tb = fact_attrs.get("total_bytes", "?")
                lvl = fact_attrs.get("level", "L1")
                ts = fact_attrs.get("tile_size", "?")
                msg = (f"Рабочий набор тайла {tb} байт превышает кэш {lvl} (32 KB). "
                       f"Рекомендуется уменьшить tile_size ({ts}) или разбить на подблоки")

            elif ir.rule_id == "PRAGMA_ALI03":
                var = fact_attrs.get("variable", "?")
                ld = fact_attrs.get("leading_dim", "?")
                rs = fact_attrs.get("row_stride", "?")
                pad = fact_attrs.get("padded_leading_dim", "?")
                msg = (f"Ведущая размерность {var}[{ld}] даёт шаг строки {rs} байт — "
                       f"не кратен 64. Рекомендуется padding до {pad} элементов")

            elif ir.rule_id == "PRAGMA_ALI04":
                var = fact_attrs.get("variable", "?")
                ld = fact_attrs.get("leading_dim", "?")
                elem = fact_attrs.get("element_size", "?")
                msg = (f"Ведущая размерность {var}[{ld}] — переменная, "
                       f"размер элемента {elem} байт. Проверьте выравнивание строк")

            elif ir.rule_id == "LOOP_INTER01":
                var = fact_attrs.get("variable", "?")
                idx = fact_attrs.get("index_expr", "?")
                iv = fact_attrs.get("inner_iv", "?")
                msg = (f"Внутренний индуктор {iv} участвует в умножении ({idx}). "
                       f"Loop interchange даст stride=1 и улучшит векторизацию")

            elif ir.rule_id == "DEP_REC01":
                dist = fact_attrs.get("max_distance", 1)
                var = fact_attrs.get("variable", "?")
                msg = (f"Рекуррентность (distance={dist}): переменная {var} зависит "
                       f"от предыдущей итерации. SIMD-векторизация невозможна "
                       f"без редукции или развёртки цикла")

            elif ir.rule_id == "DEP_UNR01":
                dist = fact_attrs.get("max_distance", 2)
                unroll = fact_attrs.get("suggested_unroll", dist)
                msg = (f"Loop-carried dependence с distance={dist} ≥ 2. "
                       f"Развёртка цикла в {unroll}× позволит векторизовать: "
                       f"каждая группа из {unroll} итераций независима")

            elif ir.rule_id == "DEP_SAFE01":
                msg = ("Все обращения в цикле независимы (distance=0). "
                       "Цикл безопасен для SIMD-векторизации без редукции")

            elif ir.rule_id == "AOS_SOA01":
                sname = fact_attrs.get("struct_name", "?")
                fields = fact_attrs.get("fields", [])
                sz = fact_attrs.get("struct_size", 0)
                arr = fact_attrs.get("array_name", "?")
                fields_str = ", ".join(fields) if fields else "?"
                msg = (f"AoS-доступ: {arr}[i].{{ {fields_str} }} (struct {sname}={sz} Б). "
                       f"Рекомендуется конверсия в SoA: отдельный массив на каждое поле "
                       f"для улучшения SIMD (stride={sz} Б → 1 элемент)")

            elif ir.rule_id == "LOOP_STR01":
                msg = ("Strip-mining рекомендован: разбейте цикл на внешний (шаг 32/64) "
                       "и внутренний (длина блока) для улучшения SIMD. "
                       "Пример: for (int ii = 0; ii < N; ii += 64) "
                       "for (int i = ii; i < min(N, ii+64); i++)")

            elif ir.rule_id == "LOOP_STR02":
                msg = ("Strip-mining + peeling: разбейте цикл на блоки по 64 итерации, "
                       "первые offset итераций обработайте отдельно (peeling) "
                       "для выравнивания границ блоков")

            elif ir.rule_id == "ALI_SCORE01":
                sc = fact_attrs.get("score", "?")
                mx = fact_attrs.get("max", "?")
                st = fact_attrs.get("status", "?")
                det = fact_attrs.get("details", [])
                # Показываем только плохие признаки
                bad = [d for d in det if d.endswith("_bad")]
                # Заменяем короткие имена на русские
                name_map = {
                    "feo_bad": "смещение первого элемента",
                    "ts_bad": "tile_size > L1",
                    "istep_bad": "шаг внутри блока >1",
                    "fbo_bad": "смещение первого блока",
                    "ld_bad": "ведущая размерность не выровнена",
                }
                bad_rus = [name_map.get(b, b) for b in bad]
                bad_str = ", ".join(bad_rus) if bad_rus else "все выровнено"
                msg = (f"Alignment Score: {sc}/{mx} ({st.upper()}). "
                       f"Проблемы: {bad_str}")

            # Interprocedural / call graph rules (пункт 1)
            elif ir.rule_id == "CG_DRV_01":
                drv = fact_attrs.get("driver", "?")
                krn = fact_attrs.get("kernel", "?")
                msg = (f"Driver→Kernel: {drv} вызывает {krn}. "
                       f"Рекомендуется: aligned pointers + omp parallel outside")

            elif ir.rule_id == "CG_KRN_01":
                fn = fact_attrs.get("function", "?")
                loops = fact_attrs.get("has_loops", "?")
                ptrs = fact_attrs.get("has_pointers", "?")
                msg = (f"Leaf kernel: {fn} (loops={loops}, pointers={ptrs}). "
                       f"Кандидат на авто-распараллеливание / векторизацию")

            elif ir.rule_id == "CG_ENT_01":
                fn = fact_attrs.get("function", "?")
                callees = fact_attrs.get("callees", [])
                callees_str = ", ".join(callees) if callees else "—"
                msg = (f"Entry point: {fn}. Внешнее API. Вызывает: {callees_str}")

            elif ir.rule_id == "SP_PAT_02":
                msg = ("CSR SpMV: gather-доступ — нужны атомики или privatisation "
                       "для parallel for (scatter-доступ к результату)")

            elif ir.rule_id == "FFT_PAT_01":
                msg = ("FFT butterfly: внутренние циклы не параллельны (butterfly dep), "
                       "SIMD возможен на innermost loop")

            # Для add_annotation строим original_fragment + suggested_rewrite,
            # чтобы annotation обрабатывался через Phase 1 (replace) в optimizer.py,
            # а не через Phase 2 (комментарии по номеру строки) — это исключает
            # ошибки позиционирования после сдвига строк от других rewrites.
            if loop_source:
                orig = indentation + loop_source.lstrip()
                indented_loop = indentation + loop_source.lstrip()
                comment_line = f"// HPC Analyzer [INFO/{ir.rule_id}]: {msg}"
                suggested = f"{indentation}{comment_line}\n{indented_loop}"
            else:
                orig = None
                suggested = None
            return [AnalysisIssue(line=line, category_id=ir.rule_id, title=rname, detail=msg,
                                  severity="INFO", recommendation=msg, fix_type="annotation",
                                  auto_safe=True,
                                  original_fragment=orig, suggested_rewrite=suggested)]
        elif ir.action_type == "reject_suggestion":
            r = ir.action_params.get("reason", "")
            return [AnalysisIssue(line=line, category_id=ir.rule_id, title="Forbidden", detail=r,
                                  severity="MEDIUM", recommendation="DO NOT: " + r, fix_type="warning", auto_safe=False)]
        return []

    def _render_pragma(self, params, loop_info=None, aligned_pointers=None):
        t = params.get("pragma", "") or params.get("pragma_template", "")
        if t:
            t = self._substitute_template_vars(t, loop_info, aligned_pointers)
            if t.startswith("#pragma"):
                return t
            return "#pragma " + t
        outer = params.get("pragma_outer", ""); inner = params.get("pragma_inner", "")
        if outer and inner:
            outer = self._substitute_template_vars(outer, loop_info, aligned_pointers)
            inner = self._substitute_template_vars(inner, loop_info, aligned_pointers)
            return "#pragma " + outer + " + #pragma " + inner
        return ""

    def _substitute_template_vars(self, text: str, loop_info=None, aligned_pointers=None) -> str:
        """Подставить ${nested_depth}, ${var}, ${vars}, ${op} из LoopInfo."""
        if loop_info is None:
            return text

        if "${nested_depth}" in text:
            # Вычисляем глубину perfect nest: спускаемся по nested[0],
            # но останавливаемся если на каком-либо уровне есть код
            # между заголовком for и телом.
            def _level_is_perfect(loop) -> bool:
                src = loop.source_text or ""
                header_end = src.find(')')
                if header_end < 0:
                    return False
                after = src[header_end + 1:].lstrip()
                if not after:
                    return False
                if after[0] == '{':
                    # Проверяем, что сразу после { идёт for, и после } ничего нет
                    close = src.rfind('}')
                    if close < 0:
                        return False
                    body = src[header_end + 1 + (len(src[header_end+1:]) - len(after)) + 1:close]
                else:
                    # Без скобок — тело должно быть for
                    return after.startswith('for')
                
                for_start = body.find('for')
                if for_start < 0:
                    return False
                if body[:for_start].strip():
                    return False
                last_close = body.rfind('}')
                if last_close < 0:
                    return False
                return not body[last_close + 1:].strip()

            depth = 1
            cur = loop_info
            while cur and cur.nested and _level_is_perfect(cur):
                depth += 1
                cur = cur.nested[0]
            text = text.replace("${nested_depth}", str(depth))

        if "${var}" in text:
            var = loop_info.reduction_vars[0] if loop_info.reduction_vars else "s"
            text = text.replace("${var}", var)

        if "${vars}" in text:
            vars_str = ", ".join(loop_info.reduction_vars) if loop_info.reduction_vars else "s"
            text = text.replace("${vars}", vars_str)

        if "${op}" in text:
            op = loop_info.reduction_op or "+"
            text = text.replace("${op}", op)

        if "${aligned_vars}" in text or "${aligned_align}" in text:
            aptrs = aligned_pointers or {}
            av = sorted(set(
                a.variable for a in loop_info.memory_accesses
                if a.first_element_offset is not None
                and a.first_element_offset == 0
                and a.variable in aptrs
            ))
            if "${aligned_vars}" in text:
                text = text.replace("${aligned_vars}", ", ".join(av) if av else "ptr")
            if "${aligned_align}" in text:
                # Берём минимальное выравнивание среди всех aligned_pointer
                aligns = [aptrs[v] for v in av if v in aptrs]
                align_val = min(aligns) if aligns else 64
                text = text.replace("${aligned_align}", str(align_val))

        if "${peel_count}" in text or "${peel_detail}" in text:
            from .ast.ir import MemoryAccessInfo
            mis = [(a.variable, a.first_element_offset, a.alignment or 8, a.dtype)
                   for a in loop_info.memory_accesses
                   if a.first_element_offset is not None
                   and a.first_element_offset > 0]
            parts = []
            for var, off, align, dtype in mis:
                elem_size = 8 if dtype in ("double", "long") else 4
                peel = off // elem_size
                parts.append(f"{var} (offset={off} B, peel={peel} iter, align={align} B)")
            detail = "; ".join(parts) if parts else "unknown"
            if "${peel_count}" in text:
                # Берём первый misaligned для peel_count
                cnt = mis[0][1] // (8 if mis[0][3] in ("double", "long") else 4) if mis else 0
                text = text.replace("${peel_count}", str(cnt))
            if "${peel_detail}" in text:
                text = text.replace("${peel_detail}", detail)

        return text

    def _extract_metrics(self, loop_ir):
        """Per-loop metrics: bytes/iter, array count, access pattern, flops."""
        m: list[HPCMetric] = []
        BYTES_BY_DTYPE = {"double": 8, "float": 4, "int": 4, "long": 8, "short": 2, "char": 1}
        for func_ir in loop_ir.functions.values():
            for loop in func_ir.loops:
                accs = loop.memory_accesses
                if not accs:
                    continue
                # Distinct arrays accessed
                distinct_arrays = len({a.variable for a in accs})
                # Total bytes per iteration (worst-case: every access is an element)
                bytes_per_iter = sum(
                    BYTES_BY_DTYPE.get(a.dtype, 8) for a in accs
                )
                m.append(HPCMetric(
                    "Bytes/iter", str(bytes_per_iter),
                    f"{distinct_arrays} arrays, {len(accs)} accesses",
                    loop.line, "",
                ))
                # Access pattern breakdown
                seq = sum(1 for a in accs if a.pattern.name == "SEQUENTIAL")
                stride = sum(1 for a in accs if a.pattern.name == "STRIDE")
                gather = sum(1 for a in accs if a.has_indirect_index)
                if seq or stride or gather:
                    parts = []
                    if seq: parts.append(f"{seq} sequential")
                    if stride: parts.append(f"{stride} strided")
                    if gather: parts.append(f"{gather} gather")
                    m.append(HPCMetric(
                        "Access pattern", ", ".join(parts),
                        f"loop line {loop.line}",
                        loop.line, "",
                    ))
                # Flops estimate from source text (rough)
                src = loop.source_text
                if src:
                    flops = len(re.findall(r"[+\-*/](?!=)", src))
                    if flops:
                        m.append(HPCMetric(
                            "FLOPs/iter", str(flops),
                            f"~{flops} arithmetic ops per iteration",
                            loop.line, "",
                        ))
                # Register pressure (variables accessed in the loop)
                vc = len({a.variable for a in accs})
                if vc >= 6:
                    m.append(HPCMetric(
                        "Register pressure", str(vc),
                        f"{vc} distinct arrays — may cause spilling",
                        loop.line, "",
                    ))
        return m

    def _extract_alignment_properties(self, loop_ir):
        """Собрать 5 свойств выравнивания для каждого цикла."""
        from .ast.ir import LoopInfo

        props: list[AlignmentProperty] = []
        for func_name, func_ir in loop_ir.functions.items():
            self._walk_alignment_props(func_ir.loops, func_name, props)
        return props

    def _walk_alignment_props(
        self, loops: list, func_name: str, props: list[AlignmentProperty]
    ) -> None:
        """Рекурсивно обойти циклы и собрать alignment-properties."""
        for loop in loops:
            lid = loop.id

            # --- Ведущая размерность (leading_dim) — по переменным ---
            seen_ld: dict[str, str] = {}
            for acc in loop.memory_accesses:
                if acc.leading_dim:
                    seen_ld.setdefault(acc.variable, acc.leading_dim)
            for var, ld in sorted(seen_ld.items()):
                props.append(AlignmentProperty(
                    loop_id=lid, function=func_name,
                    property="leading_dim", variable=var, value=ld,
                ))

            # --- Выравнивание первого элемента (first_element_offset) ---
            seen_feo: dict[str, int | None] = {}
            for acc in loop.memory_accesses:
                if acc.first_element_offset is not None:
                    seen_feo.setdefault(acc.variable, acc.first_element_offset)
            for var, off in sorted(seen_feo.items()):
                props.append(AlignmentProperty(
                    loop_id=lid, function=func_name,
                    property="first_element_offset", variable=var, value=off,
                ))

            # --- AST-нормализация индексов ---
            seen_idx: dict[str, object] = {}
            for acc in loop.memory_accesses:
                normalized = getattr(acc, "normalized_index", "") or acc.index_expr
                if not normalized:
                    continue
                seen_idx.setdefault(acc.variable, {
                    "raw": acc.index_expr,
                    "normalized": normalized,
                    "is_affine": getattr(acc, "is_affine_index", False),
                    "has_indirect": getattr(acc, "has_indirect_index", False),
                    "has_non_affine": getattr(acc, "has_non_affine_index", False),
                })
            for var, value in sorted(seen_idx.items()):
                props.append(AlignmentProperty(
                    loop_id=lid, function=func_name,
                    property="normalized_index", variable=var, value=value,
                ))

            # --- Memory regions and offset/range facts ---
            seen_regions: dict[str, object] = {}
            for acc in loop.memory_accesses:
                region = getattr(acc, "memory_region", "") or acc.variable
                kind = getattr(getattr(acc, "region_kind", None), "value", "unknown")
                seen_regions.setdefault(acc.variable, {
                    "region": region,
                    "kind": kind,
                    "access_type": acc.access_type.name,
                    "element_offset": getattr(acc, "element_offset", "") or acc.index_expr,
                    "offset_range": getattr(acc, "offset_range", None),
                    "byte_offset_range": getattr(acc, "byte_offset_range", None),
                })
            for var, value in sorted(seen_regions.items()):
                props.append(AlignmentProperty(
                    loop_id=lid,
                    function=func_name,
                    property="memory_region",
                    variable=var,
                    value=value,
                ))

            for update in loop.scalar_updates:
                if update.is_true_reduction:
                    props.append(AlignmentProperty(
                        loop_id=lid,
                        function=func_name,
                        property="scalar_reduction",
                        variable=update.target,
                        value={
                            "op": update.reduction_op,
                            "statement": update.statement_idx,
                            "verified": True,
                        },
                    ))
                elif update.reads_previous_value and update.blocking_reason:
                    props.append(AlignmentProperty(
                        loop_id=lid,
                        function=func_name,
                        property="scalar_recurrence",
                        variable=update.target,
                        value={
                            "reason": update.blocking_reason,
                            "statement": update.statement_idx,
                            "verified": False,
                        },
                    ))

            # --- Шаг между блоками (tile_size) ---
            if loop.is_tiled:
                props.append(AlignmentProperty(
                    loop_id=lid, function=func_name,
                    property="tile_size", value=loop.tile_size,
                ))

            # --- Шаг внутри блока (inner_step) ---
            if loop.inner_step is not None:
                props.append(AlignmentProperty(
                    loop_id=lid, function=func_name,
                    property="inner_step", value=loop.inner_step,
                ))

            # --- Смещение первого блока (first_block_offset) ---
            if loop.first_block_offset is not None:
                props.append(AlignmentProperty(
                    loop_id=lid, function=func_name,
                    property="first_block_offset", value=loop.first_block_offset,
                ))

            # Рекурсия во вложенные циклы
            self._walk_alignment_props(loop.nested, func_name, props)

    def _deduplicate(self, items):
        seen = set(); r = []
        for item in items:
            if item is None: continue
            key = (item.line, item.category_id, item.title, item.detail)
            if key not in seen: seen.add(key); r.append(item)

        # --- Дедупликация одинаковых прагм на одной строке ---
        remove: set[int] = set()
        by_line: dict[int, dict[str, int]] = {}  # line -> {recommendation: index}
        for idx, item in enumerate(r):
            if item.fix_type == "pragma":
                by_line.setdefault(item.line, {})
                rec = item.recommendation or ""
                # Если такая же рекомендация уже есть — удаляем текущую (дубль)
                if rec in by_line[item.line]:
                    remove.add(idx)
                else:
                    by_line[item.line][rec] = idx

        # --- Унаследованная дедупликация MEM02 ---
        mem02 = [(i, idx) for idx, i in enumerate(r) if i.category_id == "MEM02" and idx not in remove]
        if len(mem02) > 1:
            mem02.sort(key=lambda x: x[0].line)
            keep = {mem02[0][1]}
            for _, idx in mem02[1:]: remove.add(idx)

        return [i for idx, i in enumerate(r) if idx not in remove]

    def _run_llm(self, code, issues, patterns, levels, evidence_packs=None):
        """Run LLM decisions independently for every extracted loop."""
        from .llm_strategy import LLMIntegrationStrategy

        strategy = LLMIntegrationStrategy()
        self._last_llm_runs = []
        loop_ids: list[str | None] = []
        seen: set[str] = set()
        if evidence_packs:
            loop_ids.extend(evidence_packs)
            seen.update(evidence_packs)
        else:
            for pattern in patterns:
                loop_id = getattr(pattern, "loop_id", "")
                if loop_id and loop_id not in seen:
                    seen.add(loop_id)
                    loop_ids.append(loop_id)
        if not loop_ids:
            return []

        suggestions = []
        for loop_id in loop_ids:
            line = self._line_from_loop_id(loop_id)
            scoped_issues = [issue for issue in issues if issue.line == line]
            try:
                suggestions.extend(strategy.suggest(
                    code,
                    scoped_issues,
                    levels=levels,
                    loop_id=loop_id,
                    evidence_pack=(evidence_packs or {}).get(loop_id),
                ))
                run_record = getattr(strategy, "last_run_record", None)
                if run_record is not None:
                    self._last_llm_runs.append(run_record)
            except Exception:
                logger.exception("LLM strategy failed for loop %s", loop_id)
                raise
        return suggestions

    @staticmethod
    def _line_from_loop_id(loop_id):
        if not loop_id:
            return 1
        parts = str(loop_id).rsplit(":", 2)
        if len(parts) >= 2:
            try:
                return int(parts[-2])
            except ValueError:
                pass
        return 1
