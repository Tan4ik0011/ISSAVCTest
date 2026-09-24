"""Reproducible P6 evaluation harness for the ISSAVCT LLM contour.

The default provider is deterministic and performs no network access.  Live
llama-server/vLLM evaluation is an explicit opt-in mode and reuses the normal
``LLM_*`` and isolated benchmark-runner configuration.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from statistics import median
from typing import Any

from .benchmark_stats import (
    DEFAULT_MAX_SPEEDUP_CV,
    DEFAULT_PERFORMANCE_SAMPLES,
    select_strict_candidate,
)
from .evidence_pack import EvidencePack, FactEvidence, LoopBoundsEvidence
from .llm_engine import LLMEngine, VerificationStatus
from .llm_metrics import LLMRunRecord, build_llm_run_record
from .models import AnalysisResult, SQLiteRepository


DEFAULT_CORPUS = Path(__file__).resolve().parents[1] / "eval" / "llm"


def load_eval_manifest_contract(
    corpus_dir: str | Path = DEFAULT_CORPUS,
) -> dict[str, Any]:
    """Return the public, reproducibility-relevant corpus contract."""
    manifest_path = Path(corpus_dir).resolve() / "manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        "schema_version": int(payload.get("schema_version", 0)),
        "corpus_version": str(payload.get("corpus_version", "")),
        "seed": int(payload.get("seed", 0)),
        "execution_model": str(payload.get("execution_model", "")),
    }


@dataclass(frozen=True, slots=True)
class EvalCase:
    case_id: str
    category: str
    source_path: Path
    level: int
    mock_status: str
    mock_speedup: float | None
    compiler: str
    obstacle: str
    target_eligible: bool
    expected_outcome: str
    allowed_strategies: tuple[str, ...]
    required_checks: tuple[str, ...]
    input_profiles: tuple[str, ...]


class _MockBenchmarkClient:
    def __init__(self, case: EvalCase) -> None:
        self.case = case

    def run(self, original: str, candidate: str) -> dict[str, object]:
        status = self.case.mock_status
        if status == "verified":
            speedup = float(self.case.mock_speedup or 0.0)
            guarded = "ISSAVCT_ALIAS_GUARD_V1" in candidate
            rows = []
            for compiler in ("GCC -O3", "Clang -O3"):
                rows.append({
                    "config": compiler,
                    "valid": True,
                    "speedup": speedup,
                    "sample_count": 15,
                    "speedup_cv": 0.01,
                    "speedup_ci_low": round(speedup * 0.98, 6),
                    "speedup_ci_high": round(speedup * 1.02, 6),
                })
            return {
                "success": True,
                "validation_passed": True,
                "results": rows,
                "alias_guard": {
                    "required": guarded,
                    "range_proof": guarded,
                    "fast_path_verified": guarded,
                    "fallback_path_verified": guarded,
                    "both_paths_verified": guarded,
                },
            }
        if status == "mismatch":
            return {
                "success": True,
                "validation_passed": False,
                "failure_stage": "correctness",
                "results": [],
            }
        if status == "compile_failed":
            return {
                "success": False,
                "validation_passed": False,
                "failure_stage": "compile",
                "error": "mock_compile_failure",
            }
        return {
            "success": False,
            "validation_passed": False,
            "failure_stage": "sanitizer",
            "error": "mock_safety_failure",
        }


class MockEvalLLMEngine(LLMEngine):
    """Deterministic CI provider exercising schema parsing and verification."""

    def __init__(self, case: EvalCase, evidence: EvidencePack) -> None:
        super().__init__(_MockBenchmarkClient(case))
        self.case = case
        self.evidence = evidence
        self.enabled = True
        self.api_url = "mock://issavct-eval"
        self.provider = "mock"
        self.model = "issavct-deterministic-eval-v1"
        self.candidate_count = 1
        self.repair_attempts = 0

    def _call_llm(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        response_schema: dict[str, object] | None = None,
    ) -> str:
        strategies = (
            response_schema.get("properties", {})
            .get("strategy", {})
            .get("enum", [])
            if isinstance(response_schema, dict) else []
        )
        trusted_strategy = next(
            (
                str(item) for item in strategies
                if str(item).startswith("trusted.")
            ),
            None,
        )
        if self.case.mock_status == "unsupported" or trusted_strategy is None:
            limitation = (
                "generator_pending"
                if self.case.expected_outcome == "generator_pending"
                else "unsafe_eval_case"
            )
            return json.dumps({
                "status": "unsupported",
                "level": self.case.level,
                "loop_id": self.evidence.loop_id,
                "strategy": "none",
                "proposed_code": "",
                "explanation": (
                    "mock_policy_rejection"
                    if self.case.mock_status == "unsupported"
                    else "no_trusted_generator"
                ),
                "evidence_used": [],
                "limitations": [limitation],
            })
        return json.dumps({
            "status": "candidate",
            "level": self.case.level,
            "loop_id": self.evidence.loop_id,
            "strategy": trusted_strategy,
            "proposed_code": "",
            "explanation": "deterministic_mock_candidate",
            "evidence_used": ["fact:0:eval_case"],
            "limitations": [],
        })


class DeterministicEvalLLMEngine(MockEvalLLMEngine):
    """Choose a trusted plan locally, but measure it with the isolated runner.

    Never uses the manifest's synthetic outcomes or timings.
    """

    def __init__(self, case: EvalCase, evidence: EvidencePack) -> None:
        client = LLMEngine._benchmark_client_from_env()
        if client is None:
            raise RuntimeError("deterministic eval requires the isolated benchmark spool")
        LLMEngine.__init__(self, client)
        self.case, self.evidence = case, evidence
        self.enabled = True
        self.api_url = "deterministic://trusted-plans"
        self.provider = "deterministic"
        self.model = "trusted-codegen-v1"
        self.candidate_count = 1
        self.repair_attempts = 0

    def _call_llm(self, prompt: str, system_prompt: str = "", *, response_schema=None) -> str:
        strategies = (response_schema or {}).get("properties", {}).get("strategy", {}).get("enum", [])
        strategy = next((s for s in strategies if s.startswith("trusted.")), None)
        return json.dumps({
            "status": "candidate" if strategy else "unsupported",
            "level": self.case.level, "loop_id": self.evidence.loop_id,
            "strategy": strategy or "none", "proposed_code": "",
            "explanation": "deterministic_trusted_plan" if strategy else "no_trusted_plan",
            "evidence_used": ["fact:0:eval_case"] if strategy else [], "limitations": [],
        })


def load_eval_corpus(corpus_dir: str | Path = DEFAULT_CORPUS) -> list[EvalCase]:
    """Load and validate the versioned corpus manifest in deterministic order."""
    root = Path(corpus_dir).resolve()
    manifest_path = root / "manifest.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 2:
        raise ValueError("Unsupported LLM eval manifest schema_version")
    if payload.get("execution_model") != "single_thread_simd":
        raise ValueError("LLM eval corpus must use single_thread_simd")
    cases: list[EvalCase] = []
    seen: set[str] = set()
    allowed_outcomes = {
        "verified_or_verified_no_gain",
        "verified_no_gain",
        "policy_rejected",
        "unsupported_pattern",
        "generator_pending",
    }
    for raw in payload.get("cases", []):
        case_id = str(raw["id"])
        if case_id in seen:
            raise ValueError(f"Duplicate eval case id: {case_id}")
        seen.add(case_id)
        source_path = (root / str(raw["file"])).resolve()
        if root not in source_path.parents or not source_path.is_file():
            raise ValueError(f"Eval source escapes or is missing: {source_path}")
        allowed_strategies = tuple(str(item) for item in raw.get("allowed_strategies", ()))
        if any(not item.startswith("trusted.") for item in allowed_strategies):
            raise ValueError(f"Eval case {case_id} contains a non-trusted strategy")
        target_eligible = bool(raw["target_eligible"])
        expected_outcome = str(raw["expected_outcome"])
        if expected_outcome not in allowed_outcomes:
            raise ValueError(f"Eval case {case_id} has an unknown expected outcome")
        if not target_eligible and allowed_strategies:
            raise ValueError(f"Negative eval case {case_id} exposes a strategy")
        if expected_outcome == "generator_pending" and (
            not target_eligible or not allowed_strategies
        ):
            raise ValueError(
                f"Generator-pending case {case_id} must declare target strategies"
            )
        required_checks = tuple(str(item) for item in raw.get("required_checks", ()))
        input_profiles = tuple(str(item) for item in raw.get("input_profiles", ()))
        if not required_checks or not input_profiles:
            raise ValueError(f"Eval case {case_id} lacks checks or input profiles")
        cases.append(EvalCase(
            case_id=case_id,
            category=str(raw["category"]),
            source_path=source_path,
            level=int(raw.get("level", 4)),
            mock_status=str(raw["mock"]["status"]),
            mock_speedup=_optional_float(raw["mock"].get("speedup")),
            compiler=str(raw["mock"].get("compiler", "Mock C++ -O3")),
            obstacle=str(raw["obstacle"]),
            target_eligible=target_eligible,
            expected_outcome=expected_outcome,
            allowed_strategies=allowed_strategies,
            required_checks=required_checks,
            input_profiles=input_profiles,
        ))
    return sorted(cases, key=lambda item: item.case_id)


def corpus_fingerprint(corpus_dir: str | Path = DEFAULT_CORPUS) -> str:
    """Hash the manifest and source bytes so reports identify exact inputs."""
    root = Path(corpus_dir).resolve()
    digest = hashlib.sha256()
    paths = [root / "manifest.json"] + [case.source_path for case in load_eval_corpus(root)]
    for path in sorted(set(paths), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        data = path.read_bytes()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def run_llm_eval(
    db_path: str | Path,
    *,
    corpus_dir: str | Path = DEFAULT_CORPUS,
    provider: str = "mock",
    progress: bool = False,
    case_ids: tuple[str, ...] | list[str] | None = None,
    repetitions: int = 1,
) -> dict[str, Any]:
    """Run the corpus and persist all measurements in the existing SQLite DB."""
    if repetitions not in {1, 3}:
        raise ValueError("repetitions must be 1 or 3")
    if repetitions > 1:
        reports = [
            run_llm_eval(
                db_path,
                corpus_dir=corpus_dir,
                provider=provider,
                progress=progress,
                case_ids=case_ids,
                repetitions=1,
            )
            for _ in range(repetitions)
        ]
        return aggregate_eval_reports(reports)
    if provider not in {"mock", "deterministic", "live"}:
        raise ValueError("provider must be 'mock', 'deterministic' or 'live'")
    contract = load_eval_manifest_contract(corpus_dir)
    all_cases = load_eval_corpus(corpus_dir)
    requested = tuple(dict.fromkeys(str(item) for item in (case_ids or ())))
    known_ids = {case.case_id for case in all_cases}
    unknown = sorted(set(requested) - known_ids)
    if unknown:
        raise ValueError("Unknown eval case id(s): " + ", ".join(unknown))
    cases = (
        [case for case in all_cases if case.case_id in requested]
        if requested else all_cases
    )
    if not cases:
        raise ValueError("eval corpus must not be empty")
    records: list[LLMRunRecord] = []
    for case in cases:
        if progress:
            import sys
            print(f"eval {provider}: {case.case_id}", file=sys.stderr, flush=True)
        full_code, evidence = _evidence_for_case(case)
        if provider == "mock":
            engine = MockEvalLLMEngine(case, evidence)
        elif provider == "deterministic":
            engine = DeterministicEvalLLMEngine(case, evidence)
        else:
            engine = LLMEngine()
            if not engine.enabled or not engine.api_url:
                raise RuntimeError(
                    "Live eval requires LLM_ENABLED=1 and an OpenAI-compatible "
                    "llama-server or vLLM endpoint"
                )
            if engine.benchmark_client is None:
                raise RuntimeError("live eval requires the isolated benchmark spool")
        # Identical fixed budget and strict minimum for comparable eval runs.
        engine.candidate_count, engine.repair_attempts = 1, 0
        engine.min_benchmark_samples = max(15, engine.min_benchmark_samples)
        suggestions = (
            engine.suggest_intrinsics(
                full_code, loop_id=evidence.loop_id, evidence_pack=evidence
            )
            if case.level == 3
            else engine.suggest_template_libs(
                full_code, loop_id=evidence.loop_id, evidence_pack=evidence
            )
        )
        if provider == "deterministic":
            suggestions = [replace(s, llm_request_made=False, llm_time_ms=0.0)
                           for s in suggestions]
        selected_index = _select_candidate(
            suggestions,
            engine.min_speedup,
            max_cv=engine.max_benchmark_cv,
            min_samples=engine.min_benchmark_samples,
        )
        records.append(build_llm_run_record(
            loop_id=evidence.loop_id,
            levels=evidence.levels,
            evidence_pack=evidence,
            suggestions=suggestions,
            selected_index=selected_index,
            provider=engine.provider,
            model=engine.model,
            prompt_version=engine.prompt_version,
            schema_version=engine.schema_version,
            min_speedup=engine.min_speedup,
            max_benchmark_cv=engine.max_benchmark_cv,
            min_benchmark_samples=engine.min_benchmark_samples,
        ))

    fingerprint = corpus_fingerprint(corpus_dir)
    repository = SQLiteRepository(db_path)
    session = repository.save_session(
        AnalysisResult(
            analyzed_loop_count=len(cases),
            llm_runs=records,
        ),
        source_file=f"llm-eval:{fingerprint}",
        source_hash=fingerprint,
        branch=f"eval-provider:{provider}",
    )
    analysis_id = session.name
    return {
        "corpus_hash": fingerprint,
        "corpus_contract": contract,
        "implementation_hash": implementation_fingerprint(),
        "corpus_case_count": len(cases),
        "corpus_total_case_count": len(all_cases),
        "provider": provider,
        "measurement_mode": "synthetic" if provider == "mock" else "real_compilers",
        "selection_policy": {
            "min_samples": engine.min_benchmark_samples,
            "max_cv": engine.max_benchmark_cv,
            "min_speedup": max(1.0, engine.min_speedup),
            "required_compilers": ["GCC -O3", "Clang -O3"],
            "model_candidate_budget": 1, "repair_budget": 0,
            "trusted_portfolio": "all_available_strategies",
            "freeform_generation": False,
            "execution_model": "single_thread_simd",
            "selected_cases": [case.case_id for case in cases],
        },
        "analysis_id": analysis_id,
        "metrics": repository.get_llm_report(analysis_id),
        # Only the same privacy-safe summaries as the existing SQLite store.
        "cases": [{"case_id": case.case_id, "level": case.level,
                   "obstacle": case.obstacle,
                   "target_eligible": case.target_eligible,
                   "expected_outcome": case.expected_outcome,
                   "allowed_strategies": list(case.allowed_strategies),
                   "required_checks": list(case.required_checks),
                   "input_profiles": list(case.input_profiles),
                   "eligible": record.optimization_eligible,
                   "outcome": record.outcome_status,
                   "reason": record.no_result_reason,
                   "provider": record.provider, "model": record.model,
                   "candidates": [asdict(c) for c in record.candidates]}
                  for case, record in zip(cases, records)],
    }


def aggregate_eval_reports(
    reports: list[dict[str, Any]],
    *,
    required_selections: int = 2,
) -> dict[str, Any]:
    """Aggregate independent persisted eval passes using an N-of-M policy."""
    if not reports:
        raise ValueError("at least one eval report is required")
    repetitions = len(reports)
    if required_selections < 1 or required_selections > repetitions:
        raise ValueError("required_selections must fit the number of reports")
    corpus_hash = str(reports[0].get("corpus_hash", ""))
    implementation_hash = str(reports[0].get("implementation_hash", ""))
    selected_ids = tuple(
        reports[0].get("selection_policy", {}).get("selected_cases", ())
    )
    for report in reports[1:]:
        if str(report.get("corpus_hash", "")) != corpus_hash:
            raise ValueError("cannot aggregate reports from different corpora")
        if str(report.get("implementation_hash", "")) != implementation_hash:
            raise ValueError("cannot aggregate reports from different implementations")
        current_ids = tuple(
            report.get("selection_policy", {}).get("selected_cases", ())
        )
        if current_ids != selected_ids:
            raise ValueError("cannot aggregate reports with different case selections")

    cases_by_run = [
        {str(case["case_id"]): case for case in report.get("cases", [])}
        for report in reports
    ]
    if any(set(run) != set(selected_ids) for run in cases_by_run):
        raise ValueError("eval report cases do not match the selected case list")
    aggregate_cases: list[dict[str, Any]] = []
    status_distribution: dict[str, int] = {}
    stable_selected = 0
    target_eligible = 0
    for case_id in selected_ids:
        rows = [run[case_id] for run in cases_by_run]
        outcomes = [str(row.get("outcome", "unknown")) for row in rows]
        selected_count = outcomes.count("selected_accelerating")
        eligible = bool(rows[0].get("target_eligible", False))
        target_eligible += int(eligible)
        if selected_count >= required_selections:
            stability_status = "stable_selected"
            stable_selected += int(eligible)
        elif selected_count:
            stability_status = "unstable_gain"
        elif len(set(outcomes)) == 1:
            stability_status = outcomes[0]
        elif "compiler_specific_gain" in outcomes:
            stability_status = "compiler_specific_gain"
        elif "verified_no_gain" in outcomes:
            stability_status = "verified_no_gain"
        else:
            stability_status = sorted(outcomes)[0]
        status_distribution[stability_status] = (
            status_distribution.get(stability_status, 0) + 1
        )
        compiler_speedups: dict[str, list[float]] = {}
        selected_strategies: list[str] = []
        for row in rows:
            for candidate in row.get("candidates", []):
                if not candidate.get("selected"):
                    continue
                selected_strategies.append(str(candidate.get("strategy", "none")))
                for measurement in candidate.get("benchmark_speedups", []):
                    speedup = measurement.get("speedup")
                    if isinstance(speedup, (int, float)) and not isinstance(speedup, bool):
                        compiler = str(measurement.get("compiler", "unknown"))
                        compiler_speedups.setdefault(compiler, []).append(float(speedup))
        aggregate_cases.append({
            "case_id": case_id,
            "target_eligible": eligible,
            "selected_runs": selected_count,
            "required_selections": required_selections,
            "stability_status": stability_status,
            "run_outcomes": outcomes,
            "selected_strategies": selected_strategies,
            "median_selected_speedup_by_compiler": {
                compiler: round(median(values), 6)
                for compiler, values in sorted(compiler_speedups.items())
            },
        })
    stable_coverage = stable_selected / target_eligible if target_eligible else 0.0
    return {
        "corpus_hash": corpus_hash,
        "corpus_contract": reports[0].get("corpus_contract", {}),
        "implementation_hash": implementation_hash,
        "provider": reports[0].get("provider", "unknown"),
        "measurement_mode": reports[0].get("measurement_mode", "unknown"),
        "repetitions": repetitions,
        "stability_policy": {
            "required_selections": required_selections,
            "total_runs": repetitions,
            "definition": (
                "stable_selected = selected_accelerating in at least "
                f"{required_selections} of {repetitions} independent runs"
            ),
        },
        "analysis_ids": [report.get("analysis_id") for report in reports],
        "aggregate_metrics": {
            "total_unique_loops": len(aggregate_cases),
            "target_eligible_loops": target_eligible,
            "stable_selected_loop_count": stable_selected,
            "stable_performance_coverage": round(stable_coverage, 6),
            "stability_status_distribution": dict(sorted(status_distribution.items())),
        },
        "cases": aggregate_cases,
        "runs": [
            {
                "run_number": index + 1,
                "analysis_id": report.get("analysis_id"),
                "metrics": report.get("metrics", {}),
            }
            for index, report in enumerate(reports)
        ],
    }


def implementation_fingerprint() -> str:
    """Identify the verifier, generators and statistical policy, without source export."""
    digest = hashlib.sha256()
    root = Path(__file__).resolve().parent
    for name in (
        "llm_eval.py", "llm_engine.py", "llm_plan.py",
        "vectorization_ir.py", "vector_plan_validation.py",
        "vector_generators.py", "vector_portfolio.py",
        "vector_lowering/base.py", "vector_lowering/avx2.py",
        "vector_lowering/portable_simd.py", "vector_lowering/openmp_simd.py",
        "vector_lowering/branchless.py", "vector_lowering/scalar.py",
        "vector_verification_matrix.py", "benchmarker.py",
        "benchmark_queue.py", "runner.py",
        "branch_verification.py", "benchmark_stats.py",
        "candidate_verifier.py", "llm_metrics.py",
    ):
        digest.update(name.encode("ascii"))
        digest.update((root / name).read_bytes())
    return digest.hexdigest()


def _evidence_for_case(case: EvalCase) -> tuple[str, EvidencePack]:
    source = case.source_path.read_text(encoding="utf-8")
    lines = source.splitlines(keepends=True)
    begin = next(
        (index for index, line in enumerate(lines) if "EVAL_LOOP_BEGIN" in line), None
    )
    end = next(
        (index for index, line in enumerate(lines) if "EVAL_LOOP_END" in line), None
    )
    if begin is None or end is None or end <= begin + 1:
        raise ValueError(f"Missing eval loop markers in {case.source_path}")
    loop_source = "".join(lines[begin + 1:end]).rstrip("\r\n")
    loop_id = f"eval/{case.case_id}.cpp:{begin + 2}:1"
    evidence = EvidencePack(
        loop_id=loop_id,
        source_code=loop_source,
        source_start_line=begin + 2,
        source_end_line=end,
        levels=(case.level,),
        bounds=LoopBoundsEvidence(
            induction_variable="i",
            lower="0",
            lower_inclusive=True,
            upper="n",
            upper_inclusive=False,
            step=1,
            shape="ONE_D",
        ),
        facts=(FactEvidence(
            ref="fact:0:eval_case",
            name="eval_case",
            attributes={
                "category": case.category,
                "obstacle": case.obstacle,
                "target_eligible": case.target_eligible,
                "expected_outcome": case.expected_outcome,
                "allowed_strategies": list(case.allowed_strategies),
                "required_checks": list(case.required_checks),
                "input_profiles": list(case.input_profiles),
            },
            confidence=1.0,
            source="eval_manifest",
        ),),
    )
    return source, evidence


def _select_candidate(
    suggestions: list[Any],
    min_speedup: float,
    *,
    max_cv: float = DEFAULT_MAX_SPEEDUP_CV,
    min_samples: int = DEFAULT_PERFORMANCE_SAMPLES,
) -> int | None:
    return select_strict_candidate(
        suggestions,
        verified_status=VerificationStatus.VERIFIED,
        min_speedup=min_speedup,
        max_cv=max_cv,
        min_samples=min_samples,
    )


def _optional_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
