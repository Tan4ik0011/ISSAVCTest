"""Typed P4 verification facade backed exclusively by the isolated runner."""

from __future__ import annotations

import logging
import inspect
from dataclasses import asdict, dataclass, replace

from .benchmark_queue import BenchmarkQueueClient, BenchmarkQueueError
from .vector_verification_matrix import (
    FloatingPointPolicy,
    default_vector_verification_matrix,
    verification_matrix_for_plan,
    verification_matrix_to_dict,
)
from .vectorization_ir import MemoryVectorPlan
from .checked_transformations import ALIAS_VERSIONING, TransformationPlan


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CandidateVerification:
    status: str
    stage: str
    detail: str
    benchmark_result: dict[str, object] | None = None


class CandidateVerifier:
    """Map runner stages to stable public statuses without executing locally."""

    def __init__(self, client: BenchmarkQueueClient | None):
        self.client = client

    def verify(
        self,
        original: str,
        candidate: str,
        *,
        plan: MemoryVectorPlan | None = None,
        checked_plan: TransformationPlan | None = None,
    ) -> CandidateVerification:
        if self.client is None:
            return CandidateVerification(
                status="unsupported",
                stage="queue",
                detail="Изолированный benchmark-runner не настроен",
            )
        matrix_supported = self._supports_verification_matrix()
        if checked_plan is not None and not self._supports_checked_plan():
            return CandidateVerification(
                status="unsupported", stage="queue",
                detail="Изолированный runner не поддерживает проверяемые планы",
            )
        checked_matrix = default_vector_verification_matrix(
                floating_point_policy=FloatingPointPolicy.EXACT,
                max_ulp=None,
            )
        if checked_plan is not None and checked_plan.template_id == ALIAS_VERSIONING:
            checked_matrix = replace(checked_matrix, inputs=tuple(
                replace(item, expected_path="fallback") if item.size == 0 else item
                for item in checked_matrix.inputs
            ))
        matrix_payload = verification_matrix_to_dict(
            checked_matrix if checked_plan is not None else verification_matrix_for_plan(plan)
        )
        try:
            if matrix_supported:
                arguments: dict[str, object] = {"verification_matrix": matrix_payload}
                if checked_plan is not None:
                    transmitted = asdict(checked_plan)
                    if checked_plan.template_id != ALIAS_VERSIONING:
                        transmitted.pop("guarded_sources")
                    arguments["checked_plan"] = transmitted
                result = self.client.run(original, candidate, **arguments)
            else:
                # Совместимость с простыми тестовыми и внешними клиентами,
                # созданными до появления матричного контракта.
                result = self.client.run(original, candidate)
        except BenchmarkQueueError as exc:
            message = str(exc)
            logger.warning("CandidateVerifier runner error: %s", message)
            status = "timeout" if "did not respond within" in message.lower() else "infrastructure_error"
            return CandidateVerification(status=status, stage="queue", detail=message)
        except Exception as exc:
            logger.exception("Unexpected CandidateVerifier runner failure")
            return CandidateVerification(
                status="infrastructure_error",
                stage="queue",
                detail=str(exc),
            )

        stage = str(result.get("failure_stage", "benchmark"))
        if result.get("success"):
            if result.get("validation_passed"):
                matrix_result = result.get("verification_matrix")
                if matrix_supported and (
                    not isinstance(matrix_result, dict)
                    or matrix_result.get("verified") is not True
                ):
                    missing = (
                        matrix_result.get("missing_case_ids", [])
                        if isinstance(matrix_result, dict) else []
                    )
                    return CandidateVerification(
                        status="unsafe",
                        stage="verification_matrix",
                        detail=(
                            "Обязательная verification matrix покрыта не полностью"
                            + (f": {', '.join(map(str, missing))}" if missing else "")
                        ),
                        benchmark_result=result,
                    )
                alias_guard = result.get("alias_guard")
                alias_detail = ""
                if isinstance(alias_guard, dict) and alias_guard.get("required"):
                    alias_detail = (
                        "; alias guard: диапазоны доказаны, fast и scalar "
                        "fallback пути выполнены и проверены"
                    )
                return CandidateVerification(
                    status="verified",
                    stage="benchmark",
                    detail="Все P4-проверки пройдены, выходы совпали" + alias_detail,
                    benchmark_result=result,
                )
            if stage == "alias_guard":
                return CandidateVerification(
                    status="unsafe",
                    stage=stage,
                    detail=(
                        "Alias guard не подтвердил исполнение fast и scalar "
                        "fallback путей"
                    ),
                    benchmark_result=result,
                )
            if stage == "verification_matrix":
                matrix_result = result.get("verification_matrix")
                missing = (
                    matrix_result.get("missing_case_ids", [])
                    if isinstance(matrix_result, dict) else []
                )
                return CandidateVerification(
                    status="unsafe",
                    stage=stage,
                    detail=(
                        "Verification matrix не подтвердила обязательные профили"
                        + (f": {', '.join(map(str, missing))}" if missing else "")
                    ),
                    benchmark_result=result,
                )
            return CandidateVerification(
                status="mismatch",
                stage=stage if stage != "benchmark" else "correctness",
                detail="Выходы оригинала и кандидата различаются",
                benchmark_result=result,
            )

        message = str(result.get("error", "Неизвестная ошибка runner"))
        lowered = message.lower()
        if "timed out" in lowered or "exceeded" in lowered:
            status = "timeout"
        elif stage in {"parse_candidate", "compile"} or "compil" in lowered:
            status = "compile_failed"
        elif stage in {
            "alias_guard", "sanitizer", "sanitizer_correctness", "execute"
        }:
            status = "unsafe"
        elif stage in {"policy", "signature"} or any(token in lowered for token in (
            "not allowed", "rejected the job", "different public signatures",
            "unsupported preprocessor", "forbidden",
        )):
            status = "unsafe"
        else:
            status = "infrastructure_error"
        return CandidateVerification(
            status=status,
            stage=stage,
            detail=message,
            benchmark_result=result,
        )

    def _supports_verification_matrix(self) -> bool:
        return self._supports_keyword("verification_matrix")

    def _supports_checked_plan(self) -> bool:
        return self._supports_keyword("checked_plan") and self._supports_verification_matrix()

    def _supports_keyword(self, name: str) -> bool:
        if self.client is None:
            return False
        try:
            parameters = inspect.signature(self.client.run).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(
            item.name == name
            or item.kind is inspect.Parameter.VAR_KEYWORD
            for item in parameters
        )

