"""Short requests for the durable session worker; native jobs never block HTTP."""
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .candidate_patch import PatchRejected
from .session_store import SessionConflict, SessionNotFound
from .evidence_study import preview, profile_catalog


class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=100000)
    max_attempts: int = Field(default=20, ge=1, le=100)
    success_objective: Literal["confirmed_acceleration", "correct_transformation", "vectorized_transformation", "simd_transformation"] = "confirmed_acceleration"
    verification_profile: Literal["standard", "tsvc1d_v1", "tsvc151_v1"] = "standard"
    generation_strategy: Literal["hybrid", "adaptive_hybrid", "source_refactor", "direct_simd"] = "hybrid"
    search_policy: Literal["contract_family_routes_v1"] | None = None
    family_scheduler: Literal["public_cost_ucb", "public_ucb", "balanced"] | None = None
    request_key: str = Field(default_factory=lambda: uuid4().hex, min_length=8, max_length=80)
    evidence_profile: Literal["standard", "code_summary", "metrics_summary", "recommendations_summary",
                              "code_counterexample", "metrics_counterexample", "recommendations_counterexample",
                              "adaptive_metrics_counterexample", "adaptive_trusted_metrics_counterexample"] = "standard"
    study_seed: int | None = Field(default=None, ge=0, le=2147483647)
    numerical_mode: Literal['strict','tolerance'] | None = None


class AttemptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: str = Field(min_length=8, max_length=80)
    loop_id: str | None = Field(default=None, max_length=80)
    note: str = Field(default="", max_length=2000)
    base_attempt: int | None = Field(default=None, ge=1, le=100)
    repair_mode: Literal["full", "patch"] = "full"


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: str = Field(min_length=8, max_length=80)
    action: Literal["verify", "confirm", "reject", "reject_transformation", "edit"]
    attempt: int = Field(ge=1, le=100)
    revision: int = Field(ge=0)
    code: str = Field(default="", max_length=100000)
    note: str = Field(default="", max_length=2000)


class ControlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: str = Field(min_length=8, max_length=80)
    action: Literal["auto", "step", "pause", "resume", "stop", "reanalyze"]


class BudgetInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    max_attempts: int = Field(ge=1, le=100)
    request_key: str = Field(min_length=8, max_length=80)


class StrategyInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    generation_strategy: Literal['hybrid', 'adaptive_hybrid', 'source_refactor', 'direct_simd']
    request_key: str = Field(min_length=8, max_length=80)


class PolicyTransitionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    search_policy: Literal['contract_family_routes_v1']
    family_scheduler: Literal['public_cost_ucb']
    implementation_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    transition_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    source_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    expected_attempts: int = Field(ge=0, le=100)
    request_key: str = Field(min_length=8, max_length=80)


def install_session_routes(app, service, validate_size):
    def call(fn):
        try:
            return fn()
        except SessionNotFound as exc:
            raise HTTPException(404, "Сессия не найдена.") from exc
        except SessionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except PatchRejected as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/sessions", status_code=202)
    def create(payload: SessionInput):
        validate_size(payload.code)
        return call(lambda: service().create(payload.code, payload.max_attempts, payload.request_key,
                    evidence_profile=payload.evidence_profile, study_seed=payload.study_seed,
                    success_objective=payload.success_objective, verification_profile=payload.verification_profile,
                    generation_strategy=payload.generation_strategy,numerical_mode=payload.numerical_mode,
                    **({"search_policy": payload.search_policy} if payload.search_policy is not None else {}),
                    **({"family_scheduler": payload.family_scheduler} if payload.family_scheduler is not None else {})))

    @app.get("/api/evidence-profiles")
    def profiles():
        return {"profiles": profile_catalog(), "default": "standard"}

    @app.get("/api/sessions/{session_id}/prompt-preview")
    def prompt_preview(session_id: UUID, profile: str = Query(default="standard", max_length=80),
                       loop_id: str | None = Query(default=None, max_length=80),
                       seed: int | None = Query(default=None, ge=0, le=2147483647)):
        def build():
            doc = service().store.get(session_id.hex)
            if not doc.get("evidence") or not doc.get("harness_contract"):
                raise SessionConflict("Дождитесь анализа исходника и определения обвязки.")
            result = preview(doc, profile, loop_id=loop_id, seed=seed)
            settings = service().settings
            result["runtime"] = {"model": settings.llm_model, "provider": settings.llm_provider,
                "max_tokens": settings.generation_max_tokens, "context_tokens": settings.generation_context_tokens,
                "min_speedup": settings.llm_min_speedup, "max_cv": settings.llm_max_benchmark_cv,
                "min_samples": settings.llm_min_benchmark_samples,
                "session_time_budget_seconds": settings.session_time_budget_seconds}
            return result
        return call(build)

    @app.get("/api/sessions/{session_id}")
    def get(session_id: UUID):
        from .session_budget import request_budget
        doc=call(lambda: service().store.get(session_id.hex))
        doc['query_budget']=request_budget(doc,service().store)
        return doc

    @app.get("/api/sessions")
    def recent():
        return service().store.list_recent()

    @app.get("/api/sessions/{session_id}/events")
    def events(session_id: UUID, after: int = Query(default=0, ge=0)):
        return call(lambda: service().store.events(session_id.hex, after))

    @app.post("/api/sessions/{session_id}/attempts", status_code=202)
    def attempt(session_id: UUID, payload: AttemptInput):
        return call(lambda: service().generate(session_id.hex, payload.request_key, loop_id=payload.loop_id,
                                               note=payload.note, base_attempt=payload.base_attempt, repair_mode=payload.repair_mode))

    @app.post("/api/sessions/{session_id}/review", status_code=202)
    def review(session_id: UUID, payload: ReviewInput):
        return call(lambda: service().review(session_id.hex, payload.model_dump(exclude={"request_key"}), payload.request_key))

    @app.post("/api/sessions/{session_id}/control", status_code=202)
    def control(session_id: UUID, payload: ControlInput):
        return call(lambda: service().control(session_id.hex, payload.action, payload.request_key))

    @app.post('/api/sessions/{session_id}/budget', status_code=202)
    def budget(session_id: UUID, payload: BudgetInput):
        return call(lambda: service().set_budget(session_id.hex,payload.max_attempts,payload.request_key))

    @app.post('/api/sessions/{session_id}/strategy', status_code=202)
    def strategy(session_id: UUID, payload: StrategyInput):
        return call(lambda: service().set_strategy(session_id.hex, payload.generation_strategy, payload.request_key))

    @app.post('/api/sessions/{session_id}/search-policy-transition', status_code=202)
    def policy_transition(session_id: UUID, payload: PolicyTransitionInput):
        return call(lambda: service().set_search_policy_transition(
            session_id.hex, payload.model_dump(exclude={'request_key'}), payload.request_key))

    @app.post('/api/sessions/{session_id}/optimization', status_code=202)
    def optimization(session_id: UUID, payload: AttemptInput):
        if payload.loop_id or payload.note or payload.base_attempt is not None or payload.repair_mode != 'full':
            raise HTTPException(422, 'Команда цели принимает только request_key.')
        return call(lambda: service().set_optimization_target(session_id.hex, payload.request_key))

    @app.get("/api/sessions/{session_id}/export")
    def export(session_id: UUID):
        doc = call(lambda: service().store.get(session_id.hex))
        return JSONResponse(doc, headers={"Content-Disposition": f'attachment; filename="qwen-session-{session_id.hex}.json"'})
