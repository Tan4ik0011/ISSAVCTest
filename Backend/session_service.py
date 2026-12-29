"""Persistent generation/review workflow. No native candidate runs in the web process."""
from __future__ import annotations

import difflib
import logging
import math
import tempfile
import threading
import time
import uuid
from pathlib import Path

from .benchmark_queue import BenchmarkQueueClient, BenchmarkQueueError
from .benchmark_stats import strict_benchmark_decision
from .candidate_patch import (PatchRejected, apply_response, digest, harness_contract, validate_candidate,
                              function_digest, duplicate_candidate)
from .generation_client import GenerationClient, GenerationError, NoOpRepair
from .generation_context import restart_pending
from .loop_evidence import collect_loop_evidence, generation_prompt
from .session_store import SessionStore, SessionConflict
from .session_budget import request_budget,require_request_budget
from .verification_feedback import failure_details, repair_guidance

logger = logging.getLogger(__name__)


class SessionService:
    def __init__(self, settings, analyze, *, store=None, client=None, queue=None):
        self.settings = settings
        self.store = store or SessionStore(settings.session_db_path)
        self.analyze = analyze
        self.client = client or GenerationClient(settings)
        self.queue = queue or BenchmarkQueueClient(settings.benchmark_spool_dir, timeout_seconds=settings.benchmark_timeout_seconds)
        self.owner = uuid.uuid4().hex
        self.halt = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, daemon=True, name="qwen-sessions")
            self.thread.start()

    def close(self):
        self.halt.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=1)

    def create(self, source, max_attempts, request_key=None, *, evidence_profile="standard", study_seed=None,
               success_objective="confirmed_acceleration", verification_profile="standard", generation_strategy="hybrid",numerical_mode=None,
               search_policy=None, family_scheduler=None):
        from .evidence_study import validate_profile
        validate_profile(evidence_profile, study_seed)
        from .search_strategy import STRATEGIES
        if generation_strategy not in STRATEGIES:
            raise SessionConflict("Неизвестная стратегия генерации.")
        if not 1 <= max_attempts <= 100:
            raise SessionConflict("Лимит должен быть от 1 до 100.")
        if success_objective not in {"confirmed_acceleration", "correct_transformation", "vectorized_transformation", "simd_transformation"}:
            raise SessionConflict("Неизвестная цель поиска.")
        if verification_profile not in {"standard", "tsvc1d_v1", "tsvc151_v1"}:
            raise SessionConflict("Неизвестная область проверяемых входов.")
        numerical=None
        if numerical_mode=='tolerance':
            if verification_profile!='tsvc151_v1':raise SessionConflict('Численный допуск требует полной закреплённой среды TSVC151.')
            from .numerical_contract import contract
            numerical=contract('tolerance')
        elif numerical_mode not in {None,'strict'}:raise SessionConflict('Неизвестный численный режим.')
        creation_boundary = None
        if search_policy is not None and verification_profile == 'tsvc151_v1':
            from .policy_transition import creation_transition
            creation_boundary = creation_transition(digest(source), numerical)
            if creation_boundary and family_scheduler not in {None, 'public_cost_ucb'}:
                raise SessionConflict('Закреплённая основная ветвь требует public_cost_ucb.')
        doc = self.store.create(source, max_attempts, request_key, evidence_profile=evidence_profile, study_seed=study_seed,
                                success_objective=success_objective, verification_profile=verification_profile,
                                generation_strategy=generation_strategy,numerical_contract=numerical,
                                **({"search_policy": search_policy} if search_policy is not None else {}),
                                **({"family_scheduler": family_scheduler} if family_scheduler is not None else {}))
        if creation_boundary and not doc.get('policy_transition'):
            doc = self.store.mutate(doc['id'], lambda d: d.update(
                policy_transition=creation_boundary,
                search_policy_history=[creation_boundary], family_scheduler='public_cost_ucb'),
                'creation_policy_boundary')
        if "time_budget_seconds" not in doc:
            doc = self.store.mutate(doc["id"], lambda d: d.update(time_budget_seconds=self.settings.session_time_budget_seconds,
                                                                 generation_sampling_profile=self.settings.generation_sampling_profile,
                                                                 work_seconds=d.get("work_seconds", 0.0)), "budget_created")
        self.wake.set()
        return doc

    @staticmethod
    def _attempt(doc, number, revision=None):
        if number < 1 or number > len(doc["attempts"]):
            raise SessionConflict("Попытка не существует.")
        attempt = doc["attempts"][number - 1]
        current_revision = attempt["revisions"][-1]["number"] if attempt["revisions"] else 0
        if revision is not None and current_revision != revision:
            raise SessionConflict("Код изменён. Обновите страницу и проверьте текущую ревизию.")
        return attempt

    def set_budget(self, session_id, maximum, key):
        if type(maximum) is not int or not 1 <= maximum <= 100:
            raise SessionConflict('Лимит должен быть от 1 до 100.')
        def change(doc):
            if doc.get('active_job'):
                raise SessionConflict('Дождитесь окончания текущего действия.')
            if maximum < doc['max_attempts']:
                raise SessionConflict('Эта команда только повышает лимит; история попыток сохраняется.')
            if maximum != doc['max_attempts']:
                doc.setdefault('budget_history', []).append({'old':doc['max_attempts'],'new':maximum,
                    'spent':len(doc['attempts']), 'updated_at':time.time()})
                doc['max_attempts']=maximum
                doc['generation_policy']['max_restarts']=maximum-1
            if doc['status']=='exhausted' and not doc['pause_requested'] and not doc['stop_requested'] and request_budget(doc,self.store)['remaining']>0:
                doc.update(status='ready', mode='step', error=None)
        return self.store.command(session_id, {'max_attempts':maximum}, key, change)

    def set_strategy(self, session_id, strategy, key):
        from .search_strategy import STRATEGIES
        if strategy not in STRATEGIES:
            raise SessionConflict('Неизвестная стратегия генерации.')
        def change(doc):
            if doc.get('search_policy') == 'contract_family_routes_v1' and strategy != 'adaptive_hybrid':
                raise SessionConflict('Семейная политика закреплена за adaptive_hybrid. '
                                      'Для другого маршрута создайте новую сессию.')
            if doc.get('active_job') or doc.get('mode') == 'auto':
                raise SessionConflict('Дождитесь окончания текущего действия и включите пошаговый режим.')
            budget = request_budget(doc, self.store)
            if budget.get('role') == 'control' or budget.get('reason') == 'budget_history_unavailable':
                raise SessionConflict('Стратегия контрольной ветви фиксирована; неизвестная история не разрешает её менять.')
            if strategy == doc.get('generation_strategy', 'direct_simd'):
                return
            boundary = {'old': doc.get('generation_strategy', 'direct_simd'), 'new': strategy,
                        'first_attempt': len(doc['attempts']) + 1, 'updated_at': time.time(),
                        'history_preserved': True, 'model_calls': 0}
            doc.setdefault('strategy_history', []).append(boundary)
            if doc.get('evidence_profile', 'standard') != 'standard':
                doc.setdefault('study_deviations', []).append({'action': 'strategy_change', **boundary})
            doc['generation_strategy'] = strategy
        return self.store.command(session_id, {'generation_strategy': strategy}, key, change)

    def set_optimization_target(self, session_id, key):
        """Versioned primary continuation; never alter a fixed control arm."""
        from .optimization_search import TARGET
        def change(doc):
            if doc.get('active_job') or doc.get('mode') == 'auto':
                raise SessionConflict('Дождитесь окончания текущего действия и включите пошаговый режим.')
            budget = request_budget(doc, self.store)
            if budget.get('role') != 'primary':
                raise SessionConflict('Продолжение до ускорения доступно только основной ветви TSVC; контроль фиксирован.')
            if doc.get('optimization_search_target') == TARGET:
                return
            doc['optimization_search_target'] = TARGET
            doc.setdefault('objective_history', []).append({'target': TARGET,
                'first_attempt': len(doc['attempts']) + 1, 'updated_at': time.time(),
                'historical_attempts_preserved': True, 'model_calls': 0})
            if doc['status'] == 'completed' and not doc.get('pause_requested') and not doc.get('stop_requested'):
                latest = (doc.get('attempts') or [{}])[-1]
                doc['status'] = latest.get('status', 'ready')
        return self.store.command(session_id, {'optimization_search_target': TARGET}, key, change)

    def set_search_policy_transition(self, session_id, payload, key):
        """Switch future primary requests without rewriting historical attempts."""
        from .policy_transition import require_transition
        if (payload.get('search_policy') != 'contract_family_routes_v1'
                or payload.get('family_scheduler') != 'public_cost_ucb'):
            raise SessionConflict('Неизвестная политика закреплённого перехода.')

        def change(doc):
            if doc.get('active_job') or doc.get('mode') == 'auto':
                raise SessionConflict('Переход требует завершения задания и пошагового режима.')
            budget = request_budget(doc, self.store)
            if budget.get('role') != 'primary' or budget.get('reason') == 'budget_history_unavailable':
                raise SessionConflict('Переход разрешён только зарегистрированной основной ветви TSVC.')
            require_transition(doc, payload)
            old = doc.get('policy_transition')
            if old and old.get('transition_sha256') == payload['transition_sha256']:
                return
            boundary = {
                **payload, 'first_new_attempt': len(doc['attempts']) + 1,
                'previous_search_policy': doc.get('search_policy'),
                'previous_family_scheduler': doc.get('family_scheduler'),
                'previous_generation_strategy': doc.get('generation_strategy'),
                'updated_at': time.time(), 'history_preserved': True, 'model_calls': 0,
            }
            doc.setdefault('search_policy_history', []).append(boundary)
            doc.update(search_policy=payload['search_policy'],
                       family_scheduler=payload['family_scheduler'],
                       generation_strategy='adaptive_hybrid', policy_transition=boundary)

        return self.store.command(session_id, payload, key, change)

    def generate(self, session_id, key, *, loop_id=None, note="", base_attempt=None, repair_mode="full"):
        payload = {"loop_id": loop_id, "note": note, "base_attempt": base_attempt, "repair_mode": repair_mode}
        def change(doc):
            require_request_budget(doc,self.store)
            if doc.get("evidence_profile", "standard") != "standard":
                if note or base_attempt is not None or repair_mode != "full":
                    raise SessionConflict("В исследовании формат фиксирован: полная функция, без ручных подсказок и выбора основы.")
                if loop_id and doc["attempts"] and loop_id != doc["selected_loop"]:
                    raise SessionConflict("В исследовании цикл фиксируется до первой попытки.")
            if doc["stop_requested"] or doc["pause_requested"]:
                raise SessionConflict("Сессия остановлена или на паузе. Сначала возобновите её.")
            if not doc.get("harness_contract") or not (doc.get("baseline") or {}).get("validation_passed"):
                raise SessionConflict("Сначала необходима успешная проверка исходного кода.")
            if doc["attempts"] and doc["attempts"][-1]["status"] in {"awaiting_review", "needs_confirmation"}:
                raise SessionConflict("Сначала проверьте или отклоните текущий кандидат.")
            if len(doc["attempts"]) >= doc["max_attempts"]:
                raise SessionConflict("Лимит запросов к модели исчерпан.")
            if base_attempt is not None and not self._attempt(doc, base_attempt)["revisions"]:
                raise SessionConflict("У выбранной основы нет полного кода.")
            if repair_mode not in {"full", "patch"}:
                raise SessionConflict("Неизвестный формат правки.")
            if repair_mode == "patch" and (not doc["attempts"] or not self._attempt(doc, base_attempt or len(doc["attempts"]))["revisions"]):
                raise SessionConflict("Для точечной правки нужна сохранённая попытка с кодом.")
            if loop_id:
                if loop_id not in {l["id"] for l in doc["evidence"]["loops"]}:
                    raise SessionConflict("Цикл не существует.")
                doc["selected_loop"] = loop_id
            doc.update(status="preflight", stage="context_check", stage_started_at=time.time(), error=None)
        doc = self.store.enqueue(session_id, "generate", payload, key, change)
        self.wake.set()
        return doc

    def review(self, session_id, payload, key):
        action, number, revision = payload["action"], payload["attempt"], payload["revision"]
        if action in {"verify", "confirm"}:
            def change(doc):
                if doc["stop_requested"] or doc["pause_requested"]:
                    raise SessionConflict("Сначала возобновите сессию.")
                attempt = self._attempt(doc, number, revision)
                if not attempt["revisions"]:
                    raise SessionConflict("Нет полного кандидата для запуска. Сначала сохраните ручную правку.")
                if action == "verify" and attempt["status"] not in {"awaiting_review", "interrupted", "infrastructure_error", "error",
                                                                    "checked", "confirmed", "confirmation_failed", "needs_confirmation",
                                                                    "duplicate", "rejected"}:
                    raise SessionConflict("Кандидат не ожидает проверки.")
                if action == "confirm" and (attempt["status"] not in {"needs_confirmation", "interrupted", "infrastructure_error", "error"}
                        or not (attempt.get("feedback") or {}).get("decision", {}).get("eligible")):
                    raise SessionConflict("Кандидат не ожидает подтверждающего замера.")
                if action == "verify" and (attempt.get("feedback") or attempt.get("confirmation")):
                    attempt.setdefault("previous_checks", []).append({
                        "feedback": attempt.get("feedback"), "confirmation": attempt.get("confirmation"),
                        "checked_revision": attempt.get("checked_revision"), "rechecked_at": time.time()})
                    attempt.update(feedback=None, confirmation=None, checked_revision=None)
                    if (doc.get("best") or {}).get("sha256") == attempt["revisions"][-1]["sha256"]:
                        doc.setdefault("superseded_best", []).append({**doc["best"], "reason": "requested_recheck"})
                        doc["best"] = None
                    if (doc.get("best_correct") or {}).get("sha256") == attempt["revisions"][-1]["sha256"]:
                        doc.setdefault("superseded_correct", []).append({**doc["best_correct"], "reason": "requested_recheck"})
                        doc["best_correct"] = None
                attempt.update(status="confirming" if action == "confirm" else "validating", error=None)
                if number != len(doc["attempts"]):
                    # Reviewing history must not advance the latest model attempt.
                    doc["mode"] = "step"
                attempt["revisions"][-1]["approved_at"] = time.time()
                doc.update(status=attempt["status"], stage="queued_verification", stage_started_at=time.time(), error=None)
            doc = self.store.enqueue(session_id, "confirm" if action == "confirm" else "verify", payload, key, change)
        else:
            def change(doc):
                if doc["active_job"]:
                    raise SessionConflict("Дождитесь окончания текущего действия.")
                attempt = self._attempt(doc, number, revision)
                if number != len(doc["attempts"]):
                    raise SessionConflict("Изменять можно только текущую попытку.")
                if doc.get("evidence_profile", "standard") != "standard" and action != 'reject_transformation':
                    doc.setdefault("study_deviations", []).append({"action": action, "attempt": number, "revision": revision})
                if action in {'reject', 'reject_transformation'}:
                    if action == 'reject_transformation' and not attempt['revisions']:
                        raise SessionConflict('Нет полного кандидата для структурного разбора.')
                    attempt.update(status="rejected", error=payload.get("note", "Отклонено пользователем."))
                    if action == 'reject_transformation':
                        attempt['structural_review'] = {'decision': 'rejected', 'reason': attempt['error'],
                            'source_sha256': doc['source_sha256'], 'candidate_sha256': attempt['revisions'][-1]['sha256']}
                        if doc.get('numerical_contract'):attempt['structural_review']['numerical_contract_sha256']=doc['numerical_contract']['sha256']
                    candidate_sha = (
                        attempt['revisions'][-1]['sha256'] if attempt['revisions'] else None
                    )
                    for field, archive in (('best', 'superseded_best'), ('best_correct', 'superseded_correct')):
                        if (candidate_sha is not None
                                and (doc.get(field) or {}).get('sha256') == candidate_sha):
                            doc.setdefault(archive, []).append({**doc[field], 'reason': 'structural_review_rejected' if action == 'reject_transformation' else 'user_rejected'})
                            doc[field] = None
                    doc["status"] = "ready"
                elif action == "edit":
                    code = payload["code"]
                    validate_candidate(doc["source"], code, numerical_contract=doc.get("numerical_contract"))
                    attempt["revisions"].append(self._revision(doc["source"], code, "manual", revision + 1))
                    attempt.update(status="awaiting_review", feedback=None, confirmation=None, error=None)
                    # Best keeps its immutable code, never inherits the edit's verification.
                    doc["status"] = "awaiting_review"
                else:
                    raise SessionConflict("Неизвестное действие.")
            doc = self.store.command(session_id, payload, key, change)
        self.wake.set()
        return doc

    def control(self, session_id, action, key):
        if action == "reanalyze":
            def retry(doc):
                if doc["attempts"]:
                    raise SessionConflict("Повторный анализ доступен только до первого запроса Qwen. Для другого стенда создайте новую сессию.")
                doc.update(status="analyzing", error=None, mode="step", stop_requested=False,
                           pause_requested=False, baseline=None, harness_contract=None,
                           stage="analysis", stage_started_at=time.time())
            doc = self.store.enqueue(session_id, "analyze", {}, key, retry)
            self.wake.set()
            return doc
        def change(doc):
            if action == "stop":
                doc.update(stop_requested=True, mode="step", status="stopping" if doc["active_job"] else "stopped")
            elif action == "pause":
                doc.update(pause_requested=True, status="pausing" if doc["active_job"] else "paused")
            elif action == "step":
                doc["mode"] = "step"
            elif action in {"resume", "auto"}:
                doc.update(stop_requested=False, pause_requested=False, error=None)
                if action in {"auto", "step"}:
                    doc["mode"] = action
                if not doc["active_job"]:
                    doc["status"] = "ready" if not doc["attempts"] else doc["attempts"][-1]["status"]
            else:
                raise SessionConflict("Неизвестное управление сессией.")
        doc = self.store.command(session_id, {"action": action}, key, change)
        self._advance(doc)
        self.wake.set()
        return self.store.get(session_id)

    @staticmethod
    def _revision(original, code, origin, number=1):
        try:
            function_hash = function_digest(code)
        except ValueError:
            function_hash = None
        return {"number": number, "code": code, "sha256": digest(code), "function_sha256": function_hash, "origin": origin,
                "created_at": time.time(), "approved_at": None,
                "diff": "".join(difflib.unified_diff(original.splitlines(True), code.splitlines(True), fromfile="original.cpp", tofile="candidate.cpp"))}

    def _change(self, job, change, kind="state", detail=None):
        def guarded(doc):
            if doc["active_job"] != job["id"]:
                raise SessionConflict("Результат прерванного задания не применяется.")
            change(doc)
        return self.store.mutate(job["session_id"], guarded, kind, detail)

    def _record_public_cost(self, job, phase, seconds, *, number=None, usage=None):
        """Observed public work only; closed qualification never enters search."""
        if phase not in {"generation", "verification", "confirmation"}:
            raise ValueError("Not a public search phase")
        def duration(value):
            try:
                return float(value) if (not isinstance(value, bool) and
                    isinstance(value, (int, float)) and math.isfinite(value) and value >= 0) else 0.
            except OverflowError:
                return 0.
        def save(doc):
            attempt = self._attempt(doc, number or len(doc["attempts"]))
            saved = attempt.get("public_search_cost")
            cost = dict(saved) if isinstance(saved, dict) else {}
            key = phase + "_seconds"
            total = duration(cost.get(key)) + duration(seconds)
            cost.update(version="public_search_cost_v1", **{key: round(total, 6) if math.isfinite(total) else 0.})
            if isinstance(usage, dict):
                for field in ("prompt_tokens", "completion_tokens"):
                    value = usage.get(field)
                    if type(value) is int and value >= 0:
                        cost[field] = value
            attempt["public_search_cost"] = cost
        self._change(job, save, "public_search_cost")

    def _loop(self):
        while not self.halt.is_set():
            try:
                processed = self.process_one()
            except Exception:
                logger.exception("Session worker iteration failed")
                processed = False
            if not processed:
                self.wake.wait(1)
                self.wake.clear()

    def process_one(self):
        job = self.store.claim(self.owner)
        if not job:
            return False
        done = threading.Event()
        started = time.monotonic()
        def heartbeat():
            while not done.wait(5):
                self.store.renew(job["id"], self.owner)
        threading.Thread(target=heartbeat, daemon=True).start()
        try:
            doc = self.store.get(job["session_id"])
            if doc["stop_requested"] or doc["pause_requested"]:
                if job["kind"] in {"verify", "confirm"}:
                    def cancel_verification(d):
                        attempt = self._attempt(
                            d, job["payload"]["attempt"], job["payload"]["revision"]
                        )
                        attempt.update(status="interrupted", error=(
                            "Проверка отменена до запуска. "
                            "Повторите её после возобновления сессии."
                        ))
                        d.update(status="interrupted", stage="verification_cancelled",
                                 stage_started_at=time.time())
                    self._change(job, cancel_verification, "verification_cancelled",
                                 {"kind": job["kind"]})
            else:
                {"analyze": self._analyze, "generate": self._generate,
                 "verify": self._verify, "confirm": self._verify}[job["kind"]](job, doc)
        except (BenchmarkQueueError, OSError, TimeoutError) as exc:
            self._fail(job, "infrastructure_error", str(exc))
        except Exception as exc:
            logger.exception("Session job failed: %s", job["kind"])
            self._fail(job, "error", str(exc))
        finally:
            done.set()
            def duration(d):
                elapsed = time.monotonic() - started
                d["work_seconds"] = d.get("work_seconds", 0.0) + elapsed
                if job["kind"] in {"generate", "verify", "confirm"} and d["attempts"]:
                    number = job["payload"].get("attempt", len(d["attempts"]))
                    self._attempt(d, number)["updated_at"] = time.time()
            self._change(job, duration, "job_duration")
            doc = self.store.finish(job["id"], self.owner)
        if doc:
            self._advance(doc)
        return True

    def _fail(self, job, status, error):
        def change(doc):
            doc.update(status=status, mode="step", error=error[:2000])
            if doc["attempts"]:
                number = job["payload"].get("attempt", len(doc["attempts"]))
                attempt = self._attempt(doc, number)
                if attempt["status"] in {"generating", "validating", "confirming"}:
                    attempt.update(status=status, error=error[:2000])
        self._change(job, change, "job_error", {"error": error[:2000]})

    def _progress(self, job, progress):
        self._change(job, lambda d: d.update(stage=progress.get("stage"), stage_started_at=time.time()), "progress", progress)

    def _analyze(self, job, doc):
        analysis = self.analyze(doc["source"])
        with tempfile.TemporaryDirectory(prefix="qwen-evidence-") as directory:
            path = Path(directory) / "source.cpp"
            path.write_text(doc["source"], encoding="utf-8")
            evidence = collect_loop_evidence(path)
        from .tsvc_context import source_case
        tsvc_case = source_case(doc['source'])
        if tsvc_case:
            from .loop_evidence import scope_to_target
            evidence = scope_to_target(doc['source'], evidence)
        self._change(job, lambda d: d.update(analysis=analysis, evidence=evidence,
                                             selected_loop=evidence["loops"][0]["id"] if evidence["loops"] else None))
        def add_metrics(d):
            for loop in evidence["loops"]:
                flops = loop.get("floating_point_operations") or {}
                d["analysis"]["metrics"].append({"name": "FP operations / scalar iter (AST)",
                    "value": flops.get("value"), "line": loop["line"],
                    "description": flops.get("reason") or flops.get("provenance"), "context": loop["function"]})
        self._change(job, add_metrics)
        try:
            contract = harness_contract(doc["source"])
            validate_candidate(doc["source"], doc["source"], numerical_contract=doc.get("numerical_contract"))
            if not evidence["loops"]:
                raise PatchRejected("Нет поддержанного цикла.")
        except ValueError as exc:
            error_message = str(exc)
            self._change(job, lambda d: d.update(status="requires_harness", error=error_message))
            return
        self._change(job, lambda d: d.update(harness_contract=contract, stage="baseline"))
        baseline = self.queue.generated(doc["source"], doc["source"], on_progress=lambda p: self._progress(job, p),
            **({"verification_profile":doc["verification_profile"]} if doc.get("verification_profile","standard")!="standard" else {}),
            **({'numerical_contract':doc['numerical_contract'],'baseline':True} if doc.get('numerical_contract') else {}))
        def save_baseline(d):
            d.update(baseline=baseline, status="ready" if baseline.get("validation_passed") else "baseline_failed", error=baseline.get("error"))
            if baseline.get("harness_contract"):
                d["harness_contract"] = baseline["harness_contract"]
            models = (baseline.get("compiler_feedback") or {}).get("gcc_cost_models", [])
            for loop in d["evidence"]["loops"]:
                matches = [m for m in models if m.get("line") == loop["line"]]
                if len(matches) == 1:
                    loop["egunov"] = matches[0]["metrics"]
            d["evidence"]["egunov"].update(reason="SPV is a GCC cost ratio where a loop model is recorded; U, GS, RU remain unknown.")
        self._change(job, save_baseline)

    def _generate(self, job, doc):
        budget=request_budget(doc,self.store)
        if budget['remaining']<=0:
            self._change(job,lambda d:d.update(status='exhausted',mode='step',stage='request_budget',error=budget.get('reason')), 'request_budget_exhausted')
            return
        prompt = generation_prompt(doc, job["payload"].get("note", ""), base_attempt=job["payload"].get("base_attempt"),
                                   patch=job["payload"].get("repair_mode") == "patch")
        if (getattr(self.settings, "generation_cpp_transport", "plain") == "json"
                and (doc.get("harness_contract") or {}).get("kind") == "tsvc_context"):
            prompt = GenerationClient.structured_cpp_prompt(prompt)
        prompt_data = GenerationClient.prompt_data(prompt)
        automatic_repair = prompt_data.get("TASK") == "repair_failed_candidate"
        try:
            count = self.client.check_context(prompt)
        except Exception as exc:
            self._fail(job, "preflight_failed", str(exc))
            return
        admitted=False
        def reserve(d):
            nonlocal admitted
            budget=request_budget(d,self.store)
            if budget['remaining']<=0:
                d.update(status='exhausted',mode='step',stage='request_budget',error=budget.get('reason'))
                return
            if d["stop_requested"] or d["pause_requested"]:
                raise SessionConflict("Генерация отменена до отправки запроса.")
            if len(d["attempts"]) >= d["max_attempts"]:
                raise SessionConflict("Лимит попыток исчерпан.")
            d["attempts"].append({"number": len(d["attempts"]) + 1, "status": "generating",
                "created_at": time.time(), "system_prompt": GenerationClient.system_prompt(prompt), "prompt": prompt,
                "request_messages": GenerationClient.messages(prompt),
                "response_schema": GenerationClient.response_schema(prompt),
                "output_format": GenerationClient.output_format(prompt),
                "generation_parameters": GenerationClient.request_parameters(prompt),
                "restart_from_source": bool(GenerationClient.prompt_data(prompt).get("RESTART")),
                "base_attempt": job["payload"].get("base_attempt"),
                "repair_mode": job["payload"].get("repair_mode", "full"),
                "evidence_profile": d.get("evidence_profile", "standard"),
                "generation_plan": prompt_data.get("GENERATION_PLAN"),
                "prompt_tokens_estimate": count, "model": self.settings.llm_model,
                "raw_response": None, "usage": None, "revisions": [], "feedback": None, "confirmation": None, "error": None})
            d.update(status="generating", stage="qwen_request", stage_started_at=time.time())
            admitted=True
        self._change(job, reserve, "request_budget_checked")
        if not admitted:return
        self._change(job,lambda d:None,'model_request')
        request_started = time.monotonic()
        try:
            reply = self.client.generate(prompt)
        finally:
            self._record_public_cost(job, "generation", time.monotonic() - request_started)
        self._record_public_cost(job, "generation", 0., usage=reply.get("usage"))
        def response(d):
            current = d['attempts'][-1]
            current.update(**reply)
            if d.get('policy_transition'):
                from .execution_receipt import sha
                receipt = {
                    'version': 'model_generation_v43', 'job_id': job['id'],
                    'session_id': d['id'], 'attempt': current['number'],
                    'implementation_sha256': d['policy_transition']['implementation_sha256'],
                    'transition_sha256': d['policy_transition']['transition_sha256'],
                    'source_sha256': d['source_sha256'],
                    'numerical_contract_sha256': (d.get('numerical_contract') or {}).get('sha256'),
                    'messages_sha256': sha(GenerationClient.messages(prompt)),
                    'response_sha256': sha(reply), 'usage': reply.get('usage'),
                    'model': self.settings.llm_model,
                    'elapsed_seconds': time.monotonic() - request_started,
                }
                receipt['sha256'] = sha(receipt)
                current['generation_receipt'] = receipt
        self._change(job, response, "model_response")
        try:
            if automatic_repair and GenerationClient.output_format(prompt) in {
                "plain_cpp_v1", "json_cpp_v1"
            }:
                previous = prompt_data["PREVIOUS_CANDIDATE"]
                if digest(previous["candidate"]) != prompt_data.get("candidate_version"):
                    raise GenerationError("Версия основы исправления не совпала с запросом.")
                parsed = GenerationClient.parse_cpp(reply, original=doc['source'])
            elif automatic_repair:
                previous = prompt_data["PREVIOUS_CANDIDATE"]
                try:
                    if digest(previous["candidate"]) != prompt_data.get("candidate_version"):
                        raise GenerationError("Версия основы правки не совпала с запросом.")
                    parsed = GenerationClient.parse_line_repair(reply, previous["candidate"],
                        allow_header_only=(previous.get("feedback") or {}).get("failure_stage") == "compile")
                except NoOpRepair as no_op:
                    # Save the actual attempted patch as a duplicate, so the
                    # existing single-restart policy handles the repeated body.
                    parsed = no_op.parsed
            elif job["payload"].get("repair_mode") == "patch":
                base = self._attempt(doc, job["payload"].get("base_attempt") or len(doc["attempts"]))["revisions"][-1]["code"]
                parsed = GenerationClient.parse_patch(reply, base)
            else:
                parsed = GenerationClient.parse_cpp(reply, original=doc['source'])
            # Local envelope, independent of the unmodified model response.
            # Full C++ replies have no model explanation and need no second call.
            envelope = {"replacement_function": parsed.function, "required_headers": parsed.headers,
                        "explanation": parsed.explanation}
            self._change(job, lambda d: d["attempts"][-1].update(normalized_response=envelope), "response_normalized")
            code = apply_response(doc["source"], parsed.function, parsed.headers, validate=False)
        except (GenerationError, PatchRejected, ValueError) as exc:
            error_message = str(exc)
            self._change(job, lambda d: (
                d["attempts"][-1].update(status="invalid_response", error=error_message),
                d.update(status="ready")), "candidate_rejected")
            return
        try:
            validate_candidate(doc["source"], code, numerical_contract=doc.get("numerical_contract"))
            from .search_strategy import validate_route
            validate_route(code, (prompt_data.get("GENERATION_PLAN") or {}).get("route"))
        except PatchRejected as exc:
            error_message = str(exc)
            def rejected(d):
                d["attempts"][-1].update(status="policy_rejected", error=error_message, explanation=parsed.explanation,
                    patch_edits=parsed.patch_edits,
                    revisions=[self._revision(d["source"], code, "qwen")])
                d.update(status="ready")
            self._change(job, rejected, "policy_rejected")
            return
        def candidate(d):
            duplicate = duplicate_candidate(d["source"], code, d["attempts"][:-1])
            from .candidate_qualification import transformation_scope
            adaptive = d.get('generation_strategy') == 'adaptive_hybrid'
            scope = transformation_scope(d['source'], code, reject_replicated=adaptive)
            unchanged = scope != 'changed_loop_code' if adaptive else scope in {'unchanged_loop_expressions','unchanged_numerical_statements','unchanged_loops'}
            if not duplicate and unchanged:
                duplicate = {'kind':'cosmetic_source_change', 'transformation_scope':scope,
                             'reason':('No useful numerical work is assigned to distinct SIMD lanes; the packed chain replicates one scalar recurrence.' if scope=='replicated_scalar_lanes' else 'Numerical loop expressions remain unchanged after read-only integer aliases and induction names are removed.')}
            attempt = d["attempts"][-1]
            attempt.update(status="duplicate" if duplicate else "awaiting_review", duplicate_match=duplicate, explanation=parsed.explanation,
                           patch_edits=parsed.patch_edits,
                           revisions=[self._revision(d["source"], code, "qwen")])
            d["status"] = "awaiting_review" if not duplicate else "duplicate"
            if duplicate:
                if restart_pending(d):
                    d["error"] = "Повтор кода. Следующая попытка начнётся от исходника в пределах общего лимита."
                else:
                    d.update(mode="step", error="Повтор кода. Лимит повторной генерации от исходника или общий лимит исчерпан.")
        self._change(job, candidate, "candidate_created")

    def _verify(self, job, doc):
        payload = job["payload"]
        attempt = self._attempt(doc, payload["attempt"], payload["revision"])
        revision = attempt["revisions"][-1]
        if revision["approved_at"] is None:
            raise SessionConflict("Ревизия не получила разрешения на исполнение.")
        validate_candidate(doc["source"], revision["code"], numerical_contract=doc.get("numerical_contract"))
        verification_started = time.monotonic()
        try:
            result = self.queue.generated(doc["source"], revision["code"], on_progress=lambda p: self._progress(job, p),
                **({"verification_profile":doc["verification_profile"]} if doc.get("verification_profile","standard")!="standard" else {}),
                **({'numerical_contract':doc['numerical_contract']} if doc.get('numerical_contract') else {}),
                **({'measurement_phase': 0 if job['kind'] == 'confirm' else 1}
                   if doc.get('policy_transition') and doc.get('verification_profile') == 'tsvc151_v1' else {}))
        finally:
            self._record_public_cost(job, "confirmation" if job["kind"] == "confirm" else "verification",
                                     time.monotonic() - verification_started, number=payload["attempt"])
        failure = failure_details(result)
        if failure:
            result["execution_failure"] = failure
            result["repair_guidance"] = repair_guidance(result, doc.get("harness_contract"))
        gain, reason = strict_benchmark_decision(result, min_speedup=self.settings.llm_min_speedup,
                            max_cv=self.settings.llm_max_benchmark_cv, min_samples=self.settings.llm_min_benchmark_samples)
        simd = (result.get("compiler_feedback") or {}).get("packed_simd_present") is True
        if gain and not simd:
            gain, reason = False, "simd_not_confirmed"
        if failure and failure.get("tool"):
            gain, reason = False, "sanitizer_failed"
        result["decision"] = {"eligible": gain, "reason": reason, "simd_present": simd}
        from .candidate_qualification import transformation_scope
        result["transformation_scope"] = transformation_scope(doc["source"], revision["code"], reject_replicated=doc.get('generation_strategy')=='adaptive_hybrid')
        substantive = result['transformation_scope']=='changed_loop_code'
        if not substantive:
            gain,reason=False,'numerical_computation_unchanged'
            result['decision'].update(eligible=False,reason=reason)
        baseline_ops=((doc.get("baseline") or {}).get("compiler_feedback") or {}).get("packed_data_operation_count")
        baseline_compute=((doc.get("baseline") or {}).get("compiler_feedback") or {}).get("packed_compute_operation_count")
        candidate_ops=(result.get("compiler_feedback") or {}).get("packed_data_operation_count", 0)
        candidate_compute=(result.get("compiler_feedback") or {}).get("packed_compute_operation_count", 0)
        result["vectorization_decision"] = {"eligible": result.get("validation_passed") is True
            and result["transformation_scope"] == "changed_loop_code"
            and (baseline_compute == 0 if baseline_compute is not None else baseline_ops == 0) and candidate_compute > 0,
            "baseline_packed_data_operations": baseline_ops, "candidate_packed_data_operations": candidate_ops,
            "baseline_packed_compute_operations": baseline_compute,
            "candidate_packed_compute_operations":candidate_compute,
            "scope": "New packed arithmetic/comparison/blend instructions in GCC function; runtime path needs review. Zeroing and loading then returning to scalar computation alone are excluded."}
        result['simd_transformation_decision'] = {'eligible': result.get('validation_passed') is True
            and result['transformation_scope']=='changed_loop_code' and candidate_compute>0,
            'baseline_already_packed': baseline_ops is not None and baseline_ops>0,
            'scope':'Changed computation with substantive packed operations. Retained compiler SIMD is distinct from newly vectorized source; runtime path requires review.'}
        from .cost_diagnosis import diagnose
        result["cost_diagnosis"] = diagnose(doc.get("baseline"), result)
        confirming = job["kind"] == "confirm"
        status = ("confirmed" if gain else "confirmation_failed") if confirming else ("needs_confirmation" if gain else "checked")
        if result.get("failure_stage") == "infrastructure":
            status = "infrastructure_error"
        def save(d):
            current = self._attempt(d, payload["attempt"], payload["revision"])
            current.update(status=status, **{"confirmation" if confirming else "feedback": result})
            current["checked_revision"] = revision["number"]
            if result.get("harness_contract"):
                d["harness_contract"] = result["harness_contract"]
            d["status"] = status
            if status == "infrastructure_error":
                d.update(mode="step", error=result.get("error"))
            invalidated=result.get('validation_passed') is False or not substantive
            if invalidated and (d.get("best_correct") or {}).get("sha256") == revision["sha256"]:
                d.setdefault("superseded_correct", []).append({**d["best_correct"], "reason": "failed_fresh_verification" if result.get('validation_passed') is False else 'unchanged_numerical_computation'})
                d["best_correct"] = None
            if not substantive and (d.get('best') or {}).get('sha256')==revision['sha256']:
                d.setdefault('superseded_best',[]).append({**d['best'],'reason':'unchanged_numerical_computation'})
                d['best']=None
            if result.get("validation_passed") is True and result["transformation_scope"] == "changed_loop_code":
                if not d.get("best_correct") or (result["vectorization_decision"]["eligible"] and
                        not d["best_correct"]["feedback"].get("vectorization_decision",{}).get("eligible")) or (
                        result['simd_transformation_decision']['eligible'] and not d['best_correct']['feedback'].get('simd_transformation_decision',{}).get('eligible')):
                    d["best_correct"] = {"attempt": current["number"], "revision": revision["number"],
                        "code": revision["code"], "sha256": revision["sha256"], "source_sha256": d["source_sha256"],
                        "qualification": d["harness_contract"], "feedback": result,
                        "scope": "Passed recorded native checks; changed loop tokens still require review. No universal proof or speedup claim."}
                if not d.get('optimization_search_target') and (d.get("success_objective") == "correct_transformation" or (d.get("success_objective") == "vectorized_transformation"
                        and result["vectorization_decision"]["eligible"]) or (d.get('success_objective')=='simd_transformation'
                        and result['simd_transformation_decision']['eligible'])):
                    d.update(mode="step", status="completed")
            if confirming and gain:
                d["best"] = {"attempt": current["number"], "revision": revision["number"], "code": revision["code"],
                             "sha256": revision["sha256"], "source_sha256": d["source_sha256"],
                             "qualification": d["harness_contract"], "confirmation": result}
                d.update(mode="step", status="completed")
        self._change(job, save, "verification_finished", {"attempt": attempt["number"], "status": status})

    def _advance(self, doc):
        if doc["active_job"] or doc["stop_requested"] or doc["pause_requested"] or doc["mode"] != "auto":
            return
        if doc.get("work_seconds", 0) >= doc.get("time_budget_seconds", self.settings.session_time_budget_seconds):
            self.store.mutate(doc["id"], lambda d: d.update(status="time_budget_exhausted", mode="step",
                error="Лимит времени автоматического поиска исчерпан. Продолжение возможно вручную."), "time_budget_exhausted")
            return
        if doc["status"] in {"error", "infrastructure_error", "preflight_failed", "interrupted", "requires_harness", "baseline_failed", "completed"}:
            return
        try:
            attempt = doc["attempts"][-1] if doc["attempts"] else None
            if attempt and attempt["status"] in {"awaiting_review", "needs_confirmation"}:
                self.review(doc["id"], {"action": "verify" if attempt["status"] == "awaiting_review" else "confirm",
                            "attempt": attempt["number"], "revision": attempt["revisions"][-1]["number"]}, uuid.uuid4().hex)
            elif len(doc["attempts"]) < doc["max_attempts"]:
                self.generate(doc["id"], uuid.uuid4().hex)
            else:
                self.store.mutate(doc["id"], lambda d: d.update(status="exhausted", mode="step"), "budget_exhausted")
        except SessionConflict:
            pass  # A concurrent user action takes precedence.
