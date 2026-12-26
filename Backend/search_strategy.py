"""Choose a generation route, never a benchmark-specific transformation."""
import hashlib
import math

from .generation_context import CONTRACT_SEARCH_POLICY

STRATEGIES = {"hybrid", "adaptive_hybrid", "source_refactor", "direct_simd"}
FAMILY_SCHEDULERS = {"public_cost_ucb", "public_ucb", "balanced"}


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _median_cost(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    # All values are nonnegative. Halve before addition to avoid overflow.
    return ordered[middle - 1] / 2 + ordered[middle] / 2


def _public_cost(attempt):
    """Observed search cost only; missing or malformed costs stay unknown."""
    raw = attempt.get("public_search_cost") or {}
    if not isinstance(raw, dict):
        return None, "unknown"
    phases = ("generation_seconds", "verification_seconds", "confirmation_seconds")
    if any(name in raw for name in phases):
        parts = [_finite_number(raw.get(name, 0))
                 for name in phases]
        if all(value is not None for value in parts):
            seconds = _finite_number(sum(parts))
            if seconds is not None and seconds > 0:
                return seconds, "seconds"
    else:
        seconds = _finite_number(raw.get("seconds", raw.get("total_seconds")))
        if seconds is not None and seconds > 0:
            return seconds, "seconds"
    tokens = _finite_number(raw.get("tokens"))
    if tokens is None and ("prompt_tokens" in raw or "completion_tokens" in raw):
        parts = [_finite_number(raw.get(name, 0))
                 for name in ("prompt_tokens", "completion_tokens")]
        if all(value is not None for value in parts):
            tokens = _finite_number(sum(parts))
    return (tokens, "tokens") if tokens is not None and tokens > 0 else (None, "unknown")


def _public_reward(attempt):
    """Bounded public native progress; qualification outcomes are never read."""
    if attempt.get("status") in {
        "duplicate", "rejected", "invalid_response", "policy_rejected"
    }:
        return 0.0
    if (attempt.get("structural_review") or {}).get("decision") == "rejected":
        return 0.0
    feedback = attempt.get("confirmation") or attempt.get("feedback") or {}
    if not isinstance(feedback, dict):
        return 0.0
    if feedback.get("validation_passed") is not True:
        return 0.0
    scope = str(feedback.get("transformation_scope") or "")
    if scope == "source_copy" or scope.startswith("unchanged_"):
        return 0.0
    simd = any((feedback.get(key) or {}).get("eligible") is True
               for key in ("simd_transformation_decision", "vectorization_decision"))
    if not simd:
        return 0.0
    compilers = set()
    for row in feedback.get("results") or []:
        if not isinstance(row, dict):
            continue
        lower = _finite_number(row.get("speedup_ci_low"))
        if row.get("valid") is not True or lower is None or lower <= 1:
            continue
        name = str(row.get("config") or "").lower()
        if "gcc" in name or "g++" in name:
            compilers.add("gcc")
        elif "clang" in name:
            compilers.add("clang")
    if ((feedback.get("decision") or {}).get("eligible") is True
            and compilers == {"gcc", "clang"}):
        return 1.0
    return 0.35  # Correct native SIMD is progress, not a measured gain.


def _family_statistics(session, families):
    scheduler = session.get("family_scheduler") or "public_cost_ucb"
    if scheduler not in FAMILY_SCHEDULERS:
        raise ValueError("Unknown family scheduler")
    actions = {(family["id"], route): {
        "family": family["id"], "route": route, "requests": 0,
        "rewards": [], "seconds": [], "tokens": [], "bodies": set(),
        "duplicates": 0,
    } for family in families for route in ("source_refactor", "direct_simd")}
    for attempt in session.get("attempts") or []:
        plan = attempt.get("generation_plan") or {}
        if plan.get("policy") != CONTRACT_SEARCH_POLICY:
            continue
        action = actions.get((plan.get("family"), plan.get("route")))
        if action is None:
            continue
        action["requests"] += 1
        action["rewards"].append(_public_reward(attempt))
        cost, unit = _public_cost(attempt)
        if cost is not None:
            action[unit].append(cost)
        revision = (attempt.get("revisions") or [{}])[-1]
        identity = revision.get("function_sha256") or revision.get("sha256")
        if identity:
            action["bodies"].add(identity)
        action["duplicates"] += attempt.get("status") == "duplicate"
    # Units are never mixed. Tokens are the fallback only when no measured
    # seconds exist anywhere in this policy's current action history.
    unit = "seconds" if any(a["seconds"] for a in actions.values()) else "tokens"
    observed = [_median_cost(a[unit]) for a in actions.values() if a[unit]]
    typical = _median_cost(observed) if observed else None
    total = sum(a["requests"] for a in actions.values())
    records = []
    for action in actions.values():
        reward = sum(action["rewards"]) / max(1, action["requests"])
        cost = _median_cost(action[unit]) if action[unit] else None
        ratio = min(4.0, max(0.25, cost / typical)) if cost and typical else 1.0
        confidence = math.sqrt(2 * math.log(1 + total) / (1 + action["requests"]))
        denominator = ratio if scheduler == "public_cost_ucb" else 1.0
        records.append({
            "family": action["family"], "route": action["route"],
            "requests": action["requests"], "mean_public_reward": round(reward, 6),
            "cost_unit": unit if cost is not None else "unknown",
            "median_public_cost": cost, "relative_cost": round(ratio, 6),
            "score": round((reward + confidence) / denominator, 6),
            "distinct_token_bodies": len(action["bodies"]),
            "duplicates": action["duplicates"],
            "novelty_scope": (
                "token identities and public content screens; not semantic proof"
            ),
        })
    return records


def family_coverage(session, families=None):
    from .transformation_hints import transformation_families

    families = families or transformation_families(
        session["source"], session.get("numerical_contract")
    )
    return {
        "version": CONTRACT_SEARCH_POLICY,
        "actions": _family_statistics(session, families),
        "scope": (
            "Requested source families, public native outcomes and observed "
            "search cost; no held-out outcomes."
        ),
        "parameters": {
            "exploration_coefficient": 2.0, "relative_cost_bounds": [0.25, 4.0],
            "simd_without_gain_reward": 0.35, "confident_two_compiler_gain_reward": 1.0,
            "max_native_repairs": 1,
            "family_scheduler": session.get("family_scheduler") or "public_cost_ucb",
            "cost_includes": ["generation", "public_verification", "public_confirmation"],
        },
    }


def _contract_family_plan(session, attempt):
    from .transformation_hints import transformation_families

    families = transformation_families(session["source"], session.get("numerical_contract"))
    scheduler = session.get("family_scheduler") or "public_cost_ucb"
    coverage = family_coverage(session, families)
    records = coverage["actions"]
    seed = session.get("study_seed")
    seed = seed if type(seed) is int and 0 <= seed < 2147483648 else 0

    def tie(record):
        data = f"{seed}:{record['family']}:{record['route']}".encode()
        return hashlib.sha256(data).hexdigest()

    route_counts = {route: sum(r["requests"] for r in records if r["route"] == route)
                    for route in ("source_refactor", "direct_simd")}
    latest = (session.get("attempts") or [{}])[-1]
    previous = latest.get("generation_plan") or {}
    feedback = latest.get("confirmation") or latest.get("feedback") or {}
    family_ids = {f["id"] for f in families}
    repairable = (
        all(route_counts.values()) and latest.get("revisions")
        and previous.get("policy") == CONTRACT_SEARCH_POLICY
        and previous.get("family") in family_ids
        and previous.get("repair_depth", 0) < 1
        and latest.get("status") not in {"duplicate", "rejected", "invalid_response"}
        and feedback.get("validation_passed") is False
        and feedback.get("failure_stage") in {
            "parse_candidate", "compile", "correctness", "sanitizer",
            "sanitizer_correctness",
        }
    )
    repair = {}
    if not all(route_counts.values()):
        unvisited_routes = {r for r, count in route_counts.items() if not count}
        selected = min((r for r in records if r["route"] in unvisited_routes), key=tie)
        reason = "mandatory_route_coverage"
    elif repairable:
        selected = next(r for r in records if r["family"] == previous["family"]
                        and r["route"] == previous["route"])
        reason = "bounded_native_repair"
        repair = {"repairing_attempt": latest["number"], "repair_depth": 1,
                  "repair_chain_start": latest["number"]}
    elif any(not r["requests"] for r in records):
        selected = min((r for r in records if not r["requests"]), key=tie)
        reason = "unvisited_family_route"
    else:
        choices = records
        if latest.get("status") in {
            "duplicate", "rejected", "invalid_response", "policy_rejected"
        }:
            choices = [r for r in records
                       if (r["family"], r["route"]) !=
                       (previous.get("family"), previous.get("route"))] or records
        key = (lambda r: (r["requests"], tie(r))) if scheduler == "balanced" else (
            lambda r: (-r["score"], tie(r))
        )
        selected = min(choices, key=key)
        reason = scheduler
    family = next(f for f in families if f["id"] == selected["family"])
    instruction = family["instruction"]
    if repair:
        instruction = (
            "Repair the recorded public compiler/native failure once, preserving "
            "the chosen family and every SOURCE effect. " + instruction
        )
    return {
        "policy": CONTRACT_SEARCH_POLICY, "strategy": "adaptive_hybrid",
        "family_scheduler": scheduler,
        "route": selected["route"], "attempt": attempt, "extra_model_calls": 0,
        "route_counts": route_counts, "selection_reason": reason,
        "family": family["id"], "family_catalog": families,
        "family_coverage": records, "exploration_focus": family["id"],
        "exploration_instruction": instruction, "requires_proof": family["requires_proof"],
        "tie_break_seed": seed, "max_native_repairs": 1, **repair,
        "policy_parameters": coverage["parameters"],
        "scope": coverage["scope"],
    }


def _adaptive_plan(session, attempt):
    """Spend existing requests on both routes; bounded repair and source hints.

    This policy reads public request outcomes only. It does not inspect source
    names, generate transformations, or use held-out qualification results.
    Legacy hybrid remains frozen for the paired evidence comparison.
    """
    attempts = session.get('attempts', [])
    routes = ('source_refactor', 'direct_simd')
    counts = {route: sum((a.get('generation_plan') or {}).get('route') == route
                        for a in attempts) for route in routes}
    latest = attempts[-1] if attempts else {}
    previous = latest.get('generation_plan') or {}
    previous_route = previous.get('route')
    feedback = latest.get('confirmation') or latest.get('feedback') or {}
    repairable = (latest.get('revisions') and feedback.get('validation_passed') is False
                  and feedback.get('failure_stage') in
                  {'compile', 'correctness', 'sanitizer', 'sanitizer_correctness'}
                  and previous_route in routes and previous.get('policy') in {'adaptive_routes_v1','adaptive_routes_v2','adaptive_routes_v3','adaptive_routes_v4'}
                  and previous.get('repair_depth',int(bool(previous.get('repairing_attempt'))))<3
                  and latest.get('status') not in {'rejected', 'duplicate'})
    if repairable:
        route = previous_route
        focus = previous.get('exploration_focus', 'dataflow')
        reason = 'bounded_native_repair'
        instruction = ('Repair the recorded compiler or native failure in the current '
                       'implementation. Keep its route and correct computations. '
                       'Check the whole SOURCE contract, not only the recorded input.')
    else:
        route = min(routes, key=lambda value: counts[value])
        reason = 'least_visited_route'
        if latest.get('status') in {'duplicate', 'rejected', 'policy_rejected', 'invalid_response'} and previous_route in routes:
            route = next(value for value in routes if value != previous_route)
            reason = 'switch_after_unproductive_response'
        focuses = (
            ('dataflow', 'Change useful computational dataflow or redundant memory work; one-use aliases are insufficient.'),
            ('schedule', 'Explore a legal iteration organization, retaining dependent updates and exact FP expression trees.'),
            ('lane_mapping', 'Explore useful lane organization, preserving source addresses, valid ranges and tails.'),
            ('control', 'Explore independent control computation while preserving first-hit, early-exit and ordered state semantics.'),
        )
        if session.get('source'):
            from .transformation_hints import exploration_hints
            try:
                focuses = tuple(exploration_hints(session['source'])) + focuses
            except ValueError:
                pass  # Unsupported syntax is not an independence hypothesis.
        visits = sum((a.get('generation_plan') or {}).get('route') == route and
                     not (a.get('generation_plan') or {}).get('repairing_attempt') for a in attempts)
        focus, instruction = focuses[visits % len(focuses)]
    return {'policy': 'adaptive_routes_v4', 'strategy': 'adaptive_hybrid', 'route': route,
            'attempt': attempt, 'extra_model_calls': 0, 'route_counts': counts,
            'selection_reason': reason, 'exploration_focus': focus,
            'exploration_instruction': instruction,
            **({'repairing_attempt': latest['number'],
                'repair_depth':previous.get('repair_depth',int(bool(previous.get('repairing_attempt'))))+1,
                'repair_chain_start':previous.get('repair_chain_start',latest['number'])} if repairable else {}),
            'max_native_repairs':3,
            'scope': 'Public request history only; no benchmark-specific recipes or held-out results.'}


def search_plan(session):
    # Documents predating route selection retain their historical behavior.
    strategy = session.get("generation_strategy", "direct_simd")
    if strategy not in STRATEGIES:
        raise ValueError("Неизвестная стратегия генерации.")
    attempt = len(session.get("attempts", [])) + 1
    marker = session.get("search_policy")
    if marker is not None and marker != CONTRACT_SEARCH_POLICY:
        raise ValueError("Unknown search policy")
    if marker == CONTRACT_SEARCH_POLICY:
        if strategy != "adaptive_hybrid":
            raise ValueError("The contract-family policy requires adaptive_hybrid")
        return _contract_family_plan(session, attempt)
    if strategy == 'adaptive_hybrid':
        return _adaptive_plan(session, attempt)
    route = strategy
    if strategy == "hybrid":
        route = "source_refactor" if ((attempt - 1) // 2) % 2 == 0 else "direct_simd"
    focuses=(('dataflow', 'Change the computational dataflow or redundant memory work; naming an existing expression is insufficient.'),
             ('schedule','Explore a different legal iteration organization, preserving each dependent update and exact floating-point grouping.'),
             ('lane_mapping','Explore a SIMD lane organization that executes useful arithmetic; preserve aliases, bounds and tails.'),
             ('control','Explore legal predication or separation of independent control paths; preserve all observable writes.'))
    focus, instruction=focuses[(attempt-1)%len(focuses)]
    return {"policy": "paired_routes_v2", "strategy": strategy, "route": route,
            "attempt": attempt, "extra_model_calls": 0,
            "exploration_focus":focus,"exploration_instruction":instruction,
            "scope": "Route depends on attempt budget, never function names or examples."}


def attach_search_plan(payload, session):
    payload["GENERATION_PLAN"] = search_plan(session)
    if session.get('optimization_search_target'):
        payload['GENERATION_PLAN']['search_target'] = session['optimization_search_target']
    if session.get('numerical_contract'):
        payload['NUMERICAL_CONTRACT']=session['numerical_contract']
    if session.get("search_policy") == CONTRACT_SEARCH_POLICY:
        from .generation_context import attach_arithmetic_policy

        attach_arithmetic_policy(payload, session)
        harness = session.get("harness_contract") or {}
        payload["PUBLIC_REPLAY_CONTRACT"] = {
            k: harness[k] for k in ("kind", "case_id", "size_domain") if k in harness
        }
    if session.get('generation_strategy')=='adaptive_hybrid':
        from .source_obligations import source_obligations
        payload['SOURCE_OBLIGATIONS']=source_obligations(session['source'])


def validate_route(code, route):
    if route != "source_refactor":
        return
    from .candidate_patch import PatchRejected, function_contract
    from clang.cindex import TokenKind
    _, function, _ = function_contract(code)
    # AST tokens exclude comments and immutable helpers outside the function.
    names = [t.spelling for t in function.get_tokens() if t.kind == TokenKind.IDENTIFIER]
    if any(n.startswith(("_mm", "__m128", "__m256", "__m512", "__builtin_"))
           or n in {"vector_size", "ext_vector_type"} for n in names):
        raise PatchRejected("Путь C/C++ → SIMD компилятора требует обычного кода без SIMD intrinsics и векторных расширений. Перестройте функцию с сохранением её семантики.")
