"""Read-only study dashboard; all execution uses the normal session API."""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from . import tsvc_commands
from .session_budget import case_budget
from .tsvc_context import catalog


class StudyCommand(BaseModel):
    mode:Literal['strict','tolerance']
    action:Literal['start','pause','resume']
    request_key:str=Field(min_length=8,max_length=80)

class StudyAck(BaseModel):
    result:dict

def ablation_snapshot(directory,service):
    try:
        plan=json.loads((directory/'ablation-plan.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return {'status':'not_prepared','requests':0,'runs':[],'profiles':[]}
    try:
        state=json.loads((directory/'ablation-state.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        state=plan
    rows=[]
    for saved in state.get('runs',[]):
        row={k:saved.get(k) for k in ('case','profile','session_id','finished','terminal_reason','comparison_eligible','comparison_exclusion','cohort')}
        row['id']=row.get('session_id') or (row.get('cohort') or 'legacy')+'--'+row['case']+'--'+row['profile']
        row.update(requests=0,max_attempts=saved['max_attempts'],status='not_started',native_eligible=False,
                   heldout_passed=False,accepted=False,error=None)
        if row['session_id']:
            try:
                doc=service.store.get(row['session_id'])
                latest=doc['attempts'][-1] if doc['attempts'] else {}
                feedback=latest.get('confirmation') or latest.get('feedback') or {}
                row.update(requests=len(doc['attempts']),status=doc['status'],
                    native_eligible=latest.get('structural_review',{}).get('decision')!='rejected' and bool(feedback.get('simd_transformation_decision',{}).get('eligible') or feedback.get('vectorization_decision',{}).get('eligible')),
                    error=doc.get('error') or latest.get('error') or feedback.get('error'))
                q=saved.get('qualification') or {}
                row['heldout_passed']=q.get('passed') is True
                row['accepted']=row['heldout_passed'] and q.get('code_review')=='accepted' and q.get('candidate_sha256')==(doc.get('best_correct') or {}).get('sha256')
            except (ValueError,KeyError):
                row['status']='session_unavailable'
                row['requests']=saved.get('requests',0)
        rows.append(row)
    profiles=[]
    for name in plan.get('profiles',[]):
        arms=[r for r in rows if r['profile']==name and r.get('comparison_eligible') is not False]
        profiles.append({'profile':name,'cases':len(arms),'attempted':sum(r['requests']>0 for r in arms),
            'requests':sum(r['requests'] for r in arms),'native_eligible':sum(r['native_eligible'] for r in arms),
            'heldout_passed':sum(r['heldout_passed'] for r in arms),'accepted':sum(r['accepted'] for r in arms)})
    return {'status':state.get('status'),'arm_budget':plan.get('arm_budget'),'runtime':state.get('runtime') or plan.get('runtime'),
        'requests':sum(r['requests'] for r in rows),'runs':rows,'profiles':profiles,
        'comparison_excluded_cases':sorted({r['case'] for r in rows if r.get('comparison_eligible') is False}),
        'scope':'Paired evidence controls are separate from primary search results. Incomplete or unreviewed controls do not establish an evidence effect.'}

def study_snapshot(service,mode='strict'):
    base=Path(os.getenv('TSVC_STUDY_DIR','work/tsvc151-20261011'))
    directory=base/'tolerance' if mode=='tolerance' else base
    from .numerical_contract import contract
    try:control=json.loads((base/'experiment-control.json').read_text(encoding='utf8'))
    except (OSError,ValueError):control={'active_mode':'strict','paused':False}
    try:state=json.loads((directory/'run-state.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):state={'runs':[]}
    known={r['case']:r for r in state.get('runs',[])}
    try:controller_health=json.loads((base/'controller-health.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):controller_health={'status':'unknown'}
    ablation=ablation_snapshot(directory,service)
    try:paired_results=json.loads((directory/'paired-results.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):paired_results={'status':'not_available','conclusion':'Контроль ещё не завершён.'}
    if paired_results.get('protocol')!=state.get('protocol'):
        paired_results={'status':'not_available','conclusion':'Для текущей версии ещё нет контрольного отчёта.'}
    try:storage_audit=json.loads((directory/'storage-audit/results.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):storage_audit={}
    try:original_isa=json.loads((directory/'original-isa/results.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):original_isa={}
    if original_isa.get('source_sha256') != catalog().get('source_sha256'):
        original_isa={}
    rows=[]
    for case in catalog()['cases']:
        correct={}
        doc={}
        row={k:case[k] for k in ('id','groups','compiler_stratum','original_status','original_loop_lines','minimum_n')}
        saved=known.get(case['id'],{})
        carried=saved.get('carried_requests',0)
        fallback_requests=saved.get('primary_requests',max(carried,saved.get('requests',carried)-saved.get('ablation_requests',0)))
        row.update(status=saved.get('status','not_started'),requests=fallback_requests,carried_requests=carried,session_id=saved.get('session_id'),
            terminal_reason=saved.get('terminal_reason'),finished=saved.get('finished',False),
            qualification=saved.get('qualification'),confirmed_speed=False,native_correct=False,new_simd=False,loop_missed_new_simd=False,adapted_new_simd=False,error=None)
        row['structural_audit']=saved.get('structural_audit')
        row['numerical_error']=None
        row['useful_simd']={'status':'not_checked','independent_used_lanes':None}
        row['search_target']=saved.get('search_target')
        row['optimization_confirmed']=False
        isa=original_isa.get('cases',{}).get(case['id'],{})
        scalar_verified=all(isa.get(compiler,{}).get('packed_compute_count') == 0 for compiler in ('gcc','clang'))
        row['original_scalar_verified']=scalar_verified
        row['original_isa']=isa
        if mode=='tolerance' and isa:
            row['compiler_stratum']='missed_both' if scalar_verified else 'compiler_simd_or_mixed'
            row['original_status']={name:'no packed compute' if isa.get(key,{}).get('packed_compute_count')==0 else 'packed compute present'
                for name,key in [('GCC','gcc'),('Clang','clang')]}
        if row['session_id']:
            try:
                doc=service.store.get(row['session_id'])
                row.update(status=doc['status'],stage=doc.get('stage') if doc.get('active_job') else None,
                    requests=carried+len(doc['attempts']),objective=doc.get('success_objective'),verification_profile=doc.get('verification_profile'),error=doc.get('error'),
                    generation_strategy=doc.get('generation_strategy','direct_simd'),evidence_profile=doc.get('evidence_profile'))
                correct=doc.get('best_correct') or {}
                if saved.get('search_target'):
                    from .optimization_search import (
                        original_confirmation,
                        qualified_revision,
                        retained_acceptances,
                        verified_storage_record,
                    )
                    retained=retained_acceptances(saved,doc)
                    row['retained_accepted_candidates']=len(retained)
                    row['current_qualification']=row.get('qualification')
                    record=storage_audit.get(case['id'],{})
                    optimized=[q for q in retained if original_confirmation(doc,q) or verified_storage_record(doc,q,record)]
                    selected=(optimized or retained)[-1] if retained else None
                    row['optimization_confirmed']=bool(optimized)
                    row['search_status']=('optimized' if optimized else
                        'budget_exhausted_without_speed' if saved.get('terminal_reason')=='request_budget_exhausted' else
                        'correct_simd_searching_speed' if retained and not saved.get('finished') else
                        'awaiting_review' if (saved.get('qualification') or {}).get('code_review')=='pending' else
                        saved.get('terminal_reason') or 'searching')
                    if selected:
                        attempt,revision=qualified_revision(doc,selected)
                        correct={'sha256':revision['sha256'],'source_sha256':doc['source_sha256'],
                            'feedback':attempt.get('confirmation') or attempt.get('feedback') or {}}
                        row['qualification']=selected
                        row['accepted_candidate']={k:selected.get(k) for k in ('source_sha256','candidate_sha256','attempt','revision')}
                    else:
                        correct={}
                row['native_correct']=bool(correct)
                row['adapted_new_simd']=correct.get('feedback',{}).get('vectorization_decision',{}).get('eligible') is True
                row['loop_missed_new_simd']=row['adapted_new_simd'] and row['compiler_stratum']=='missed_both'
                row['new_simd']=row['loop_missed_new_simd'] and scalar_verified
                row['confirmed_speed']=bool(doc.get('best'))
                if saved.get('search_target'):
                    row['confirmed_speed']=bool(doc.get('best')) and (doc.get('best') or {}).get('sha256')==correct.get('sha256')
                row['speed_storage']=(doc.get('best') or {}).get('confirmation',{}).get('measurement_protocol',{}).get('benchmark_storage','adapted_or_legacy')
                audit=storage_audit.get(case['id'],{})
                if audit.get('candidate_sha256')==correct.get('sha256') and audit.get('source_sha256')==doc.get('source_sha256'):
                    row['original_storage_audit']={k:audit.get(k) for k in ('confirmed','scope','independent_measurements','finite_verification_cases_per_compiler')}
                    row['original_storage_audit']['results']=[{k:r.get(k) for k in ('config','valid','speedup','speedup_ci_low','speedup_ci_high','speedup_cv','sample_count')} for r in audit.get('results',[])]
                row['speed']=[{'compiler':r['config'],'speedup':r.get('speedup'),'ci_low':r.get('speedup_ci_low'),'ci_high':r.get('speedup_ci_high')} for r in (doc.get('best') or {}).get('confirmation',{}).get('results',[])]
                latest=doc['attempts'][-1] if doc['attempts'] else {}
                rejection=latest.get('structural_review') or {}
                if rejection.get('decision')=='rejected' and rejection.get('candidate_sha256')==(row.get('qualification') or {}).get('candidate_sha256'):
                    row['qualification']={**row['qualification'],'code_review':'rejected'}
                row['generation_route']=(latest.get('generation_plan') or {}).get('route')
                feedback=latest.get('confirmation') or latest.get('feedback') or {}
                row['numerical_error']=feedback.get('numerical_error')
                row['failure_stage']=feedback.get('failure_stage') or (latest.get('status') if latest.get('error') else None)
                row['error']=row['error'] or latest.get('error') or feedback.get('error')
            except (ValueError,KeyError):row['status']='session_unavailable'
        row['primary_requests']=row['requests']
        row['ablation_requests']=sum(r['requests'] for r in ablation['runs'] if r['case']==row['id'])
        row['requests']+=row['ablation_requests']
        row['search_request_limit']=saved.get('search_request_limit',20)
        row['lifetime_request_limit']=saved.get('lifetime_request_limit',20)
        q=row.get('qualification') or {}
        row['heldout_passed']=q.get('passed') is True
        row['reviewed']=q.get('code_review')=='accepted'
        row['accepted']=row['heldout_passed'] and row['reviewed'] and row['native_correct'] and q.get('candidate_sha256')==correct.get('sha256')
        row['useful_simd']={'status':'accepted_with_structural_review' if row['accepted'] else
            'rejected' if (row.get('current_qualification') or q).get('code_review')=='rejected' else 'not_established',
            'independent_used_lanes':(row.get('structural_audit') or {}).get('lane_width') if row['accepted'] else None}
        # Read all registered histories even before this mode creates its session.
        # A stale saved reservation or absent session must never imply zero cost.
        budget=case_budget(row['id'],service.store,base)
        available=budget.get('reason')!='budget_history_unavailable'
        row['budget_history_status']='available' if available else 'unavailable'
        row['budget_history_source']='registered_session_store'
        row['budget_reason']=budget.get('reason')
        row['lifetime_requests']=budget.get('lifetime_spent')
        row['reserved_for_controls']=budget.get('reserved_for_controls')
        row['ablation_reserved_requests']=row['reserved_for_controls']
        row['remaining_requests']=budget['remaining']
        if available:
            row['lifetime_request_limit']=budget['lifetime_limit']
        rows.append(row)
    groups=[]
    for name in sorted({g for row in rows for g in row['groups']}):
        members=[r for r in rows if name in r['groups']]
        attempted=[r for r in members if r['requests']>0]
        groups.append({'group':name,'functions':len(members),'attempted':len(attempted),
            'native_correct':sum(r['native_correct'] for r in members),'new_simd':sum(r['new_simd'] for r in members),
            'heldout_passed':sum(r['heldout_passed'] for r in members),'accepted':sum(r['accepted'] for r in members),
            'confirmed_speed':sum(r['confirmed_speed'] and r['accepted'] for r in members),
            'accepted_fraction_of_attempted':sum(r['accepted'] for r in attempted)/len(attempted) if attempted else None})
    return {'protocol':state.get('protocol'),'controller':controller_health,'lifetime_request_limit':state.get('lifetime_request_limit',20),
        'implementation_sha256': state.get('implementation_sha256'),
        'controller_sha256': state.get('controller_sha256'),
        'recorded_ui_sha256': state.get('ui_sha256'),
        'numerical_mode':mode,'numerical_contract':state.get('numerical_contract') or contract(mode),
        'prepared':bool(state.get('runs')),'experiment_control':control,
        'pending_commands':tsvc_commands.pending(service.store) if hasattr(service.store,'connection') else [],
        'verification_scope':{'kind':'finite_tsvc_domain', 'sizes':'positive multiples of 40, up to 32000; case minimum applies',
            'heldout_scenarios':256, 'configurations':4, 'matrix_extent':256,
            'arguments':'upstream TSVC arg_info values; n1=n3=1, s1=1, s2=2',
            'fp':contract(mode)['formula']+'; '+contract(mode)['zero'],
            'generalization':'Other argument values, arbitrary programs and universal equivalence are not established.'},
        'total':len(rows),'attempted':sum(r['requests']>0 for r in rows),
        'requests':sum(r['requests'] for r in rows),'primary_requests':sum(r['primary_requests'] for r in rows),
        'ablation':ablation,'paired_comparison':paired_results,'accepted':sum(r['accepted'] for r in rows),
        'new_simd':sum(r['new_simd'] for r in rows),'loop_missed_new_simd':sum(r['loop_missed_new_simd'] for r in rows),
        'accepted_new_simd':sum(r['new_simd'] and r['accepted'] for r in rows),
        'original_scalar_missed_functions':sum(r['original_scalar_verified'] and r['compiler_stratum']=='missed_both' for r in rows),
        'adapted_new_simd':sum(r['adapted_new_simd'] for r in rows),
        'confirmed_speed':sum(r['confirmed_speed'] and r['accepted'] for r in rows),
        'original_storage_confirmed_speed':sum((r.get('original_storage_audit') or {}).get('confirmed') is True and r['accepted'] for r in rows),
        'optimization_confirmed':sum(r['optimization_confirmed'] and r['accepted'] for r in rows),
        'optimization_search_active':sum(bool(r.get('search_target')) and not r['finished'] for r in rows),
        'groups':groups,'failures':dict(Counter(r['failure_stage'] for r in rows if r.get('failure_stage'))),'cases':rows,
        'scope':'Groups overlap. Native checks, held-out qualification, manual code review and confirmed acceleration are distinct. Incomplete coverage cannot establish a best group.'}

def install_tsvc_routes(app,get_service):
    from fastapi import HTTPException

    from . import tsvc_commands
    @app.get('/api/tsvc151')
    def snapshot(mode:Literal['strict','tolerance']='strict'):return study_snapshot(get_service(),mode)
    @app.post('/api/tsvc151/control',status_code=202)
    def command(payload:StudyCommand):
        try:
            tsvc_commands.require_compatible_implementation(payload.mode, payload.action)
            return tsvc_commands.submit(get_service().store,payload.mode,payload.action,payload.request_key)
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc
    @app.get('/api/tsvc151/commands')
    def commands():return {'commands':tsvc_commands.pending(get_service().store)}
    @app.post('/api/tsvc151/commands/{seq}/ack')
    def ack(seq:int,payload:StudyAck):
        try:return tsvc_commands.acknowledge(get_service().store,seq,payload.result)
        except ValueError as exc:raise HTTPException(409,str(exc)) from exc
    @app.get('/api/tsvc151/source/{case_id}')
    def source(case_id:str):
        from fastapi import HTTPException
        case=next((r for r in catalog()['cases'] if r['id']==case_id),None)
        if case is None:raise HTTPException(404,'Функция TSVC не найдена.')
        root=Path(__file__).resolve().parents[1]
        return {'code':(root/case['source']).read_text(encoding='utf-8'),'verification_profile':'tsvc151_v1',
            'success_objective':'simd_transformation',
            'case':case_id,'groups':case['groups']}
