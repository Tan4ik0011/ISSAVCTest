"""Deterministic discovery, generation and isolated verification of MVV."""
from __future__ import annotations

from dataclasses import asdict
import difflib
import hashlib

from .benchmark_queue import BenchmarkQueueError
from .checked_transformations import PlanRejected
from .checked_leading_vectors import (
    ATOL, RTOL, MAX_COLUMNS, build_leading_vectors_candidate,
    discover_leading_vectors_plans, analyze_leading_vectors, numeric_config,
)
from .checked_row_simd import build_row_candidates, ROW_VARIANTS
from .row_simd_selection import select_row_candidate, COMPILERS
from .row_scenario import build_row_scenario


def run_leading_vectors(source, client, *, loop_offset=None, allow_numeric_tolerance=False, numeric_policy_name=None, template_id=None,scalar_bindings=None):
    try:
        plans = discover_leading_vectors_plans(source)
        if template_id is not None:
            plans = tuple(p for p in plans if p.template_id==template_id)
        if loop_offset is not None:
            plans = tuple(p for p in plans if p.loop_offset == loop_offset)
        if not plans:
            return {"status": "no_safe_plan", "reason_code": "select_loop"}
        if len(plans)>1:
            return {"status":"ambiguous_loop","offered_plans":[asdict(p) for p in plans]}
        plan = plans[0]
    except PlanRejected as exc:
        return {"status": "no_safe_plan", "reason_code": exc.code, "reason": str(exc)}
    shape = analyze_leading_vectors(source,loop_offset=plan.loop_offset)
    config = numeric_config(shape.scalar_type)
    policy = {"kind": "numeric_tolerance", "absolute_tolerance": config["atol"], "relative_tolerance": config["rtol"]}
    if not allow_numeric_tolerance or numeric_policy_name not in {None,config["policy"]}:
        return {"status": "numeric_policy_required", "reason_code": "floating_point_policy",
                "reason": f"N1/N4/МВВ меняют порядок суммирования: выберите {config['policy']} для atol={config['atol']}, rtol={config['rtol']}.",
                "numeric_policy": policy, "plan": asdict(plan)}
    try:
        scenario=build_row_scenario(shape,plan.source_sha256,scalar_bindings)
    except PlanRejected as exc:
        return {'status':exc.code,'reason_code':exc.code,'reason':str(exc),'plan':asdict(plan),
                'numeric_policy':policy,'parameters':dict(shape.parameter_types),'role_expressions':dict(shape.role_expressions)}
    candidate = build_leading_vectors_candidate(source, plan)
    try:
        result = client.leading_vectors(source, candidate, plan=asdict(plan),**({'scalar_bindings':scalar_bindings or {}} if scenario['explicit'] else {}))
    except (BenchmarkQueueError, OSError) as exc:
        return {"status": "infrastructure_error", "reason": str(exc), "plan": asdict(plan)}
    if result.get("success") is not True or result.get("validation_passed") is not True:
        return {"status": "verification_failed", "reason_code": result.get("failure_stage", "verification"),
                "reason": result.get("error", "Runner verification failed"), "plan": asdict(plan),
                "numeric_policy": policy, "benchmark": result}
    if result.get("source_sha256") != plan.source_sha256:
        return {"status": "verification_failed", "reason_code": "source_hash"}
    if scenario['explicit'] and (result.get('scenario_sha256')!=scenario['sha256'] or result.get('scenario')!=scenario['contract']):
        return {'status':'verification_failed','reason_code':'scenario_identity'}
    candidates = build_row_candidates(source,plan)
    hashes = {v:hashlib.sha256(c.encode()).hexdigest() for v,c in candidates.items()}
    if result.get("candidate_hashes") != hashes:
        return {"status":"verification_failed", "reason_code":"candidate_hashes"}
    if result.get("schema_version")==3:
        return _geometry_result(source,plan,shape,scenario,policy,result,scalar_bindings)
    record_sets = [result.get("verification",[])]
    if shape.embedded:
        record_sets.append(result.get("kernel_verification",[]))
    expected = {(c,v) for c in COMPILERS for v in ROW_VARIANTS}
    try:
        complete = all(len(records)==6 and {(r["compiler"],r["variant"]) for r in records}==expected for records in record_sets)
        complete = complete and all(r[k].get("verified") is True and r[k].get("cases")==config["cases"]
            and r[k].get("fast_cases",0)>0 and r[k].get("fallback_cases",0)>0
            for records in record_sets for r in records for k in ("optimized","asan_ubsan"))
    except (KeyError,TypeError,AttributeError):
        complete = False
    if not complete:
        return {"status":"verification_failed", "reason_code":"portfolio_verification"}
    selection = select_row_candidate(result.get("performance",[]),ROW_VARIANTS)
    if result.get("selection") != selection:
        return {"status":"verification_failed", "reason_code":"selection_mismatch"}
    selected = selection["selected_variant"]
    retained = selected=="original"
    candidate = source if retained else candidates[selected]
    return {
        "status": "original_retained" if retained else "verified", "plan": asdict(plan), "candidate_code": candidate,
        "selected_variant":selected, "selection":selection, "reason":selection["reason"],
        'scenario':scenario['contract'],'scenario_sha256':scenario['sha256'],
        "context":{"embedded":shape.embedded,"surrounding_loops":shape.context_loops,"timing_scope":"whole_function"},
        "diff": "".join(difflib.unified_diff(source.splitlines(True), candidate.splitlines(True), fromfile="original.cpp", tofile="leading_vectors.cpp")),
        "correctness": "original_retained" if retained else "verified_with_tolerance", "numeric_policy": policy,
        "vectorization": result.get("vectorization", []), "performance": result.get("performance", []),
        "toolchain": result.get("toolchain", {}), "benchmark": result,
        "scalar_type":shape.scalar_type,
        "geometry": {"vector_width": config["width"], "alignment_bytes": 32,
                     "period": f"{config['width']} / gcd(lda, {config['width']})", "max_columns_fast_path": MAX_COLUMNS,
                     "boundary_policy": "active elements only", "preparation_in_timing": selected=="MVV"},
        "polly": {"status": "not_run"},
    }


def _geometry_result(source,plan,shape,scenario,policy,result,scalar_bindings):
    from .row_portfolio_harness import verification_case_count
    from .row_geometry_selection import select_geometry_candidates,build_geometry_dispatch,confirm_dispatch_selection,finish_dispatch_selection
    from dataclasses import asdict
    cases=verification_case_count(numeric_config(shape.scalar_type)['width'])
    def verified(records,variants):
        try:
            return len(records)==2*len(variants) and {(r['compiler'],r['variant']) for r in records}=={(c,v) for c in COMPILERS for v in variants} and all(
                r[mode].get('verified') is True and r[mode].get('cases')==cases and r[mode].get('fast_cases',0)>0 and r[mode].get('fallback_cases',0)>0
                for r in records for mode in ('optimized','asan_ubsan'))
        except (TypeError,KeyError,AttributeError):return False
    if result.get('kernel_ir')!=asdict(shape.kernel_ir) or result.get('scenario')!=scenario['contract'] or result.get('scenario_sha256')!=scenario['sha256']:
        # JSON transports tuples as lists.
        import json
        if result.get('kernel_ir')!=json.loads(json.dumps(asdict(shape.kernel_ir))) or result.get('scenario')!=scenario['contract'] or result.get('scenario_sha256')!=scenario['sha256']:
            return {'status':'verification_failed','reason_code':'geometry_identity'}
    if not verified(result.get('verification'),ROW_VARIANTS): return {'status':'verification_failed','reason_code':'portfolio_verification'}
    selection=select_geometry_candidates(result.get('performance'),shape)
    attempts=result.get('dispatcher_attempts',[])
    if not isinstance(attempts,list) or len(attempts)>3:return {'status':'verification_failed','reason_code':'dispatcher_protocol'}
    for index,attempt in enumerate(attempts):
        if not isinstance(attempt,dict):return {'status':'verification_failed','reason_code':'dispatcher_protocol'}
        if selection['selected_variant']=='original' or selection.get('dispatcher_confirmed'):
            return {'status':'verification_failed','reason_code':'dispatcher_protocol'}
        stage=build_geometry_dispatch(source,plan,selection,scalar_bindings)
        if attempt.get('source_sha256')!=hashlib.sha256(stage.encode()).hexdigest() or not verified(attempt.get('verification'),('adaptive',)):
            return {'status':'verification_failed','reason_code':'dispatcher_verification'}
        selection=confirm_dispatch_selection(selection,attempt.get('performance',[]))
    selection=finish_dispatch_selection(selection,len(attempts))
    # libm on Windows and Linux may differ by one ULP in geometric means.
    # Decisions, samples and code hashes remain exact; normalize only the
    # derived floating metadata before comparing the recomputed selection.
    def canonical(value):
        if isinstance(value,float):return round(value,12)
        if isinstance(value,dict):return {k:canonical(v) for k,v in value.items()}
        if isinstance(value,list):return [canonical(v) for v in value]
        return value
    if canonical(selection)!=canonical(result.get('selection')):return {'status':'verification_failed','reason_code':'selection_mismatch'}
    dispatcher=build_geometry_dispatch(source,plan,selection,scalar_bindings)
    if result.get('dispatcher_sha256')!=hashlib.sha256(dispatcher.encode()).hexdigest():return {'status':'verification_failed','reason_code':'dispatcher_hash'}
    retained=selection['selected_variant']=='original'
    if not retained and (not verified(result.get('dispatcher_verification'),('adaptive',)) or not selection.get('dispatcher_confirmed')):
        return {'status':'verification_failed','reason_code':'dispatcher_verification'}
    candidate=source if retained else dispatcher
    return {'status':'original_retained' if retained else 'verified','candidate_code':candidate,'selected_variant':selection['selected_variant'],
        'selection':selection,'reason':selection['reason'],'plan':asdict(plan),'numeric_policy':policy,
        'correctness':'original_retained' if retained else 'verified_with_tolerance','scalar_type':shape.scalar_type,
        'scenario':scenario['contract'],'scenario_sha256':scenario['sha256'],'kernel_ir':result['kernel_ir'],
        'context':result['context'],'performance':result['performance'],'benchmark':result,'toolchain':result['toolchain'],'vectorization':result.get('vectorization',[]),
        'geometry':{'vector_width':numeric_config(shape.scalar_type)['width'],'alignment_bytes':32,'max_columns_fast_path':1048576,
            'update_tile_elements':8192,'complete_dot_before_update':True,'preparation_in_timing':True},
        'diff':''.join(difflib.unified_diff(source.splitlines(True),candidate.splitlines(True),fromfile='original.cpp',tofile='row_portfolio.cpp'))}
