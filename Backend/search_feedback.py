"""Bounded facts about prior requests. Never supplies transformation recipes."""
from __future__ import annotations

import copy

from .candidate_patch import function_contract


def _reviewed_feedback(feedback, structural):
    if not feedback or structural.get('decision') != 'rejected':
        return feedback
    reviewed = copy.deepcopy(feedback)
    for name in ('decision', 'vectorization_decision', 'simd_transformation_decision'):
        if reviewed.get(name):
            reviewed[name].update(eligible=False, reason='structural_review_rejected')
    reviewed.update(structural_review=structural, accepted=False,
        validation_scope='Historical recorded native checks; later structural review rejected acceptance.')
    return reviewed


def attach_search_feedback(payload, session):
    attempts = session.get('attempts', [])
    if not attempts:
        return
    from .generation_context import CONTRACT_SEARCH_POLICY
    if session.get("search_policy") == CONTRACT_SEARCH_POLICY:
        from .search_strategy import family_coverage
        payload["FAMILY_COVERAGE"] = family_coverage(session)
    latest = attempts[-1]
    if session.get("search_policy") == CONTRACT_SEARCH_POLICY:
        from .cost_diagnosis import diagnose

        # Recompute from native public fields. Never forward an arbitrary
        # stored diagnosis or any qualification object to the model.
        payload["PUBLIC_COST_DIAGNOSIS"] = diagnose(
            session.get("baseline"), latest.get("confirmation") or latest.get("feedback")
        )
    structural = latest.get('structural_review') or {}
    previous = payload.get('PREVIOUS_CANDIDATE') or {}
    if structural.get('decision') == 'rejected' and previous.get('feedback'):
        # Native reports are immutable. Model-facing eligibility must reflect
        # the later review, while retaining the finite native correctness fact.
        previous['feedback'] = _reviewed_feedback(previous['feedback'], structural)
    outcome = {'attempt': latest['number'], 'status': latest['status'],
               'diagnostic': (latest.get('error') or '')[:1200],
               'duplicate_match': latest.get('duplicate_match'),
               'structural_review': latest.get('structural_review'),
               'finish_reason': latest.get('finish_reason'),
               'usage': latest.get('usage')}
    if latest.get('finish_reason') == 'length':
        outcome['instruction'] = ('The response exhausted its token budget and was not executed. '
            'Return a compact complete function, omit explanations and repeated environment declarations. '
            'Do not continue the incomplete response or remove required tail handling.')
    elif latest.get('structural_review', {}).get('decision') == 'rejected':
        outcome['instruction'] = ('Native correctness does not establish a useful transformation. '
            'Address the structural review using a different computational change; preserve SOURCE semantics.')
    elif latest['status'] == 'duplicate':
        outcome['instruction'] = ('This function repeats SOURCE or a recorded candidate. '
            'Formatting, comments and includes do not change its computation. Produce a different legal implementation.')
    history = []
    seen = set()
    catalogue=[]
    body_ids={}
    for attempt in attempts:
        revisions=attempt.get('revisions') or []
        revision=revisions[-1] if revisions else {}
        feedback=attempt.get('confirmation') or attempt.get('feedback') or {}
        review=attempt.get('structural_review') or {}
        identity=revision.get('function_sha256') or revision.get('sha256')
        if identity and identity not in body_ids:body_ids[identity]=len(body_ids)+1
        catalogue.append([attempt['number'],attempt['status'],body_ids.get(identity),
            feedback.get('failure_stage'),feedback.get('transformation_scope'),review.get('decision')])
    for attempt in reversed(attempts):
        revisions = attempt.get('revisions') or []
        if not revisions:
            continue
        revision = revisions[-1]
        identity = revision.get('function_sha256') or revision['sha256']
        if identity in seen:
            continue
        seen.add(identity)
        try:
            _, function, _ = function_contract(revision['code'])
        except ValueError:
            continue
        raw = revision['code'].encode()
        code = raw[function.extent.start.offset:function.extent.end.offset].decode()
        review = attempt.get('structural_review') or {}
        feedback = _reviewed_feedback(attempt.get('confirmation') or attempt.get('feedback') or {}, review)
        history.append({'attempt': attempt['number'], 'status': attempt['status'],
            'body_id':body_ids.get(identity), 'code_excerpt': code[:1000], 'excerpt_partial': len(code) > 1000,
            'validation_passed': feedback.get('validation_passed'),
            'simd_transformation_decision': feedback.get('simd_transformation_decision'),
            'accepted': feedback.get('accepted'), 'validation_scope': feedback.get('validation_scope'),
            'structural_review': attempt.get('structural_review')})
        # Retain both the oldest rejected pattern and recent distinct patterns;
        # a long search must not forget its first repeated implementation.
    selected=history[:2]
    if len(history)>2:selected.append(history[-1])
    payload['REQUEST_OUTCOME'] = outcome
    payload['SEARCH_HISTORY'] = {'candidates': list(reversed(selected)),
        'request_catalogue':catalogue,
        'request_catalogue_fields':['attempt','status','body_id','failure_stage','transformation_scope','structural_decision'],
        'distinct_bodies':len(history),'body_excerpts_omitted':max(0,len(history)-len(selected)),
        'duplicate_requests': sum(a['status'] == 'duplicate' for a in attempts),
        'scope': 'Recorded responses and checks, not algorithm suggestions or held-out results.'}
