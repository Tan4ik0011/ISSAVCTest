"""SHA-bound retained acceptances and the stricter primary search endpoint.

No model code, qualification inputs, or held-out outcomes are generated here.
"""
from .candidate_patch import digest
from .benchmark_stats import strict_benchmark_decision

TARGET = 'confirmed_original_storage_acceleration'


def qualified_revision(doc, qualification):
    transition = doc.get('policy_transition')
    if transition and qualification.get('implementation_sha256') != transition['implementation_sha256']:
        return None
    if not qualification.get('passed') or qualification.get('code_review') != 'accepted':
        return None
    if qualification.get('source_sha256', doc.get('source_sha256')) != doc.get('source_sha256'):
        return None
    if doc.get('numerical_contract') and qualification.get('numerical_contract_sha256')!=doc['numerical_contract']['sha256']:
        return None
    sha = qualification.get('candidate_sha256')
    for attempt in reversed(doc.get('attempts', [])):
        revisions = attempt.get('revisions') or []
        if not revisions or revisions[-1].get('sha256') != sha:
            continue
        revision = revisions[-1]
        if attempt.get('checked_revision') != revision.get('number') or digest(revision.get('code', '')) != sha:
            continue
        if attempt.get('status') in {'rejected', 'awaiting_review', 'validating', 'infrastructure_error', 'interrupted'}:
            continue
        review = attempt.get('structural_review') or {}
        if review.get('decision') == 'rejected' and review.get('candidate_sha256') == sha:
            continue
        feedback = attempt.get('confirmation') or attempt.get('feedback') or {}
        if feedback.get('validation_passed') is not True:
            continue
        if not ((feedback.get('simd_transformation_decision') or {}).get('eligible') or
                (feedback.get('vectorization_decision') or {}).get('eligible')):
            continue
        return attempt, revision
    return None


def retained_acceptances(row, doc):
    qualifications = [*(row.get('accepted_candidates') or []), row.get('qualification') or {}]
    found = {}
    for q in qualifications:
        pair = qualified_revision(doc, q)
        if pair:
            attempt, revision = pair
            found[revision['sha256']] = {**q, 'source_sha256': doc['source_sha256'],
                'attempt': attempt['number'], 'revision': revision['number']}
    return list(found.values())


def original_confirmation(doc, qualification):
    pair = qualified_revision(doc, qualification)
    if not pair:
        return None
    attempt, revision = pair
    reports = [attempt.get('feedback') or {}, attempt.get('confirmation') or {}]
    from .execution_receipt import independent
    if not independent(doc, revision, reports):
        return None
    for report in reports:
        if doc.get('numerical_contract'):
            numeric=doc['numerical_contract'];measured=report.get('measurement_protocol') or {}
            if (report.get('numerical_contract') or {}).get('sha256')!=numeric['sha256'] or measured.get('candidate_flags')!=numeric['candidate_flags'] or measured.get('speed_baseline_flags')!=numeric['speed_baseline_flags']:
                return None
        if report.get('validation_passed') is not True or (report.get('measurement_protocol') or {}).get('benchmark_storage') != 'original_global_arrays':
            return None
        passed, _ = strict_benchmark_decision(report, min_speedup=1., max_cv=.10, min_samples=15)
        if not passed:
            return None
    return {'source_sha256': doc['source_sha256'], 'candidate_sha256': revision['sha256'],
        **({'numerical_contract_sha256':doc['numerical_contract']['sha256']} if doc.get('numerical_contract') else {}),
        'attempt': attempt['number'], 'revision': revision['number'], 'confirmed': True,
        'independent_measurements': 2, 'discovery': reports[0]['results'], 'results': reports[1]['results'],
        **({'execution_receipts': [report['execution_receipt'] for report in reports]}
           if doc.get('policy_transition') else {}),
        'verification_profile': doc.get('verification_profile'),
        'finite_verification_cases_per_compiler': qualification.get('unique_scenarios'),
        'scope': 'Two independent paired measurements with original global arrays, n=32000; restoration outside timing; exact numerical checks and structural acceptance.',
        'provenance': 'SHA-bound historical attempt reports; no new model request or benchmark.'}


def verified_storage_record(doc, qualification, record):
    """The saved auxiliary legacy measurements must also have both series."""
    if not qualified_revision(doc, qualification) or not record.get('confirmed') or record.get('independent_measurements') != 2:
        return False
    if doc.get('policy_transition'):
        # Old auxiliary series do not prove execution under the new verifier.
        return False
    if record.get('candidate_sha256') != qualification.get('candidate_sha256') or record.get('source_sha256') != doc.get('source_sha256'):
        return False
    if doc.get('numerical_contract') and record.get('numerical_contract_sha256')!=doc['numerical_contract']['sha256']:return False
    for key in ('discovery', 'results'):
        report = {'success': True, 'validation_passed': True, 'simd_present': True, 'results': record.get(key) or []}
        if not strict_benchmark_decision(report, min_speedup=1., max_cv=.10, min_samples=15)[0]:
            return False
    return True


def refresh_optimization(row, doc, storage_record=None):
    if row.get('search_target') != TARGET:
        return
    if row.get('historical_optimization_confirmed'):
        # The immutable boundary records completed historical endpoints. They
        # remain historical successes, without acquiring new-phase provenance.
        row.update(finished=True, optimization_confirmed=True,
                   terminal_reason='historical_original_storage_confirmed')
        return
    row['accepted_candidates'] = retained_acceptances(row, doc)
    records = []
    for q in row['accepted_candidates']:
        record = original_confirmation(doc, q)
        if record:
            records.append(record)
        elif verified_storage_record(doc, q, storage_record or {}):
            records.append(storage_record)
    # Keep an earlier optimized candidate even when a later attempt failed.
    row['optimization_confirmed'] = bool(records)
    if records:
        row['optimized_candidate'] = max(records, key=lambda r: min(x['speedup_ci_low'] for x in r['results']))
    else:
        row.pop('optimized_candidate', None)
    if row.get('terminal_reason') in {'paused', 'stopped', 'heldout_qualification_failed'}:
        return
    if records:
        row.update(finished=True, terminal_reason='optimized_original_storage_confirmed')
        return
    used = row.get('carried_requests', 0) + len(doc.get('attempts', []))
    budget = doc.get('query_budget') or {}
    exhausted = (used >= row.get('search_request_limit', 100) or
        used + row.get('ablation_requests', 0) >= row.get('lifetime_request_limit', 100) or
        budget.get('remaining') == 0)
    latest = (doc.get('attempts') or [{}])[-1]
    pending = doc.get('active_job') or latest.get('status') in {'awaiting_review', 'needs_confirmation'}
    revisions = latest.get('revisions') or []
    feedback = latest.get('confirmation') or latest.get('feedback') or {}
    native_eligible = bool((feedback.get('simd_transformation_decision') or {}).get('eligible') or
                           (feedback.get('vectorization_decision') or {}).get('eligible'))
    q = row.get('qualification') or {}
    # The last reserved request must still get its qualification and review.
    pending = pending or (native_eligible and latest.get('status') != 'rejected' and revisions and
        q.get('candidate_sha256') != revisions[-1].get('sha256'))
    review_pending = q.get('passed') and q.get('code_review') == 'pending'
    if exhausted and not pending and not review_pending:
        row.update(finished=True, terminal_reason='request_budget_exhausted')
    elif (row.get('terminal_reason') in {'accepted_after_structural_review', 'accepted_without_speed_continue', 'optimized_original_storage_confirmed'} or
          (row.get('terminal_reason') is None and row['accepted_candidates'] and q.get('code_review') == 'accepted')):
        row.update(finished=False, terminal_reason='accepted_without_speed_continue')


def selection_already_checked(row, doc):
    latest = (doc.get('attempts') or [{}])[-1]
    revisions = latest.get('revisions') or []
    if not revisions:
        return False
    sha = revisions[-1].get('sha256')
    return any(q.get('passed') and q.get('code_review') == 'accepted' and q.get('candidate_sha256') == sha
               for q in retained_acceptances(row, doc))
