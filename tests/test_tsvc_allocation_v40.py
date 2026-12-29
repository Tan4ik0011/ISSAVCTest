import copy
import importlib
import pytest

allocation = importlib.import_module('work.tsvc151-20261011.allocation')
modes = importlib.import_module('work.tsvc151-20261011.mode_comparison')
reports = importlib.import_module('work.tsvc151-20261011.progress_reports')


def test_initial_traversal_and_reserved_visit_keep_the_durable_cursor():
    rows = [{'requests': 30}, {'requests': 1}]
    assert allocation.choose(rows, {'round': 1, 'case_index': 0}) == (0, 'first_coverage', 'pinned_first_traversal')
    assert allocation.choose(rows, {'round': 2, 'case_index': 0, 'starting_attempts': 2}) == (0, 'resume_visit', 'durable_request_cursor')


def test_floor_counts_both_modes_and_controls_and_skips_closed_functions():
    rows = [{'primary_requests': 2, 'other_primary_requests': 6, 'ablation_requests': 2},
            {'requests': 1, 'finished': True}, {'requests': 9}, {'requests': 2}]
    index, stage, _ = allocation.choose(rows, {'round': 2, 'case_index': 0})
    assert index == 2 and stage == 'ten_lifetime_requests'
    rows[2]['lifetime_observed_requests'] = 10
    assert allocation.choose(rows, {'round': 2, 'case_index': 0})[0] == 3
    with pytest.raises(ValueError):
        allocation.observed_spend({'requests': -1})


def test_adaptive_allocation_reserves_general_exploration_and_ignores_rejected_code():
    rows = [{'requests': 10}, {'requests': 10, 'accepted_candidates': [{'candidate_sha256': 'retained'}]}]
    for visit in range(3):
        assert allocation.choose(rows, {'round': 3, 'case_index': 0, 'allocation_visits': visit})[0] == 1
    assert allocation.choose(rows, {'round': 3, 'case_index': 0, 'allocation_visits': 3})[0] == 0
    doc = {'attempts': [{'revisions': [{}], 'feedback': {'validation_passed': True, 'simd_transformation_decision': {'eligible': True}}}]}
    assert allocation.public_signal(doc) == 3
    doc['attempts'][0]['structural_review'] = {'decision': 'rejected'}
    assert allocation.public_signal(doc) == 0
    assert allocation.public_signal({'attempts': [{'revisions': [{}], 'status': 'duplicate'}]}) == 0


def test_new_control_creation_namespace_preserves_historical_keys():
    ablation = importlib.import_module('work.tsvc151-20261011.ablation')
    plan = {'implementation_sha256': 'implementation'}
    row = {'source_sha256': 'source', 'profile': 'profile'}
    assert ablation.creation_key(plan, row) == ablation.digest('implementationsourceprofile')[:40]
    assert ablation.creation_key({**plan, 'creation_namespace': 'strict-pair'}, row) != ablation.creation_key(plan, row)


def test_registered_tolerance_and_numeric_work_remains_visible_to_controller(tmp_path,monkeypatch):
    from eval.qwen_evidence_study import write
    pipeline = importlib.import_module('work.tsvc151-20261011.pipeline')
    monkeypatch.setattr(pipeline, 'OUT', tmp_path)
    for folder in (tmp_path, tmp_path/'tolerance', tmp_path/'mode-compare-strict'):
        folder.mkdir(exist_ok=True)
        for name in ('run-state.json', 'ablation-state.json'):
            write(folder/name, {'runs': [{'finished': True}]})
    write(tmp_path/'experiment-registry.json', {'directories': ['tolerance', 'mode-compare-strict']})
    assert not pipeline.work_available()
    write(tmp_path/'mode-compare-strict/ablation-state.json', {'runs': [{'finished': False}]})
    assert pipeline.work_available()
    write(tmp_path/'experiment-registry.json', {'directories': ['../outside']})
    with pytest.raises(ValueError): pipeline.work_available()


def pair_fixture():
    plan = {'protocol': 'test', 'cases': ['a', 'b'], 'arm_budget': 3, 'runtime': {'model': 'fixed'}}
    row = {'case': 'a', 'profile': modes.PROFILE, 'source_sha256': 'source', 'seed': 1001,
           'max_attempts': 3, 'session_id': 'strict-a', 'finished': True, 'terminal_reason': 'arm_budget_exhausted'}
    states = {mode: {'runs': [dict(row, case=c, session_id=mode+'-'+c) for c in plan['cases']]}
              for mode in ('strict', 'tolerance')}
    docs = {mode+'-'+c: {'source_sha256': 'source', 'evidence_profile': modes.PROFILE, 'study_seed': 1001,
            'generation_strategy': 'hybrid', 'generation_sampling_profile': 'qwen_thinking',
            'numerical_contract': {'mode': mode}, 'attempts': [{}, {}, {}]}
            for mode in ('strict', 'tolerance') for c in plan['cases']}
    return plan, states, docs


def test_incomplete_mode_arm_never_produces_final_statistical_tests():
    plan, states, docs = pair_fixture()
    states['strict']['runs'][0].update(finished=False, terminal_reason='awaiting_structural_review',
        qualification={'passed': True, 'code_review': 'pending'})
    result = modes.paired_summary(plan, states, docs)
    assert result['completed_arms'] == 3 and result['review_pending'] == 1
    assert not result['complete'] and result['tests'] == []


def test_complete_failed_pair_is_reported_as_no_confirmed_difference():
    result = modes.paired_summary(*pair_fixture())
    assert result['complete'] and result['completed_arms'] == 4
    assert len(result['tests']) == 2 and all(t['bonferroni_p'] == 1 for t in result['tests'])


@pytest.mark.parametrize('mutation', ['source', 'cap', 'mode', 'profile', 'seed', 'strategy'])
def test_numerical_pairs_reject_changed_sources_caps_or_generation_settings(mutation):
    plan, states, docs = pair_fixture()
    doc = docs['strict-a']
    if mutation == 'source': doc['source_sha256'] = 'other'
    elif mutation == 'cap': states['strict']['runs'][0]['max_attempts'] = 4
    elif mutation == 'mode': doc['numerical_contract']['mode'] = 'tolerance'
    elif mutation == 'profile': doc['evidence_profile'] = 'code_counterexample'
    elif mutation == 'seed': doc['study_seed'] = 7
    elif mutation == 'strategy': doc['generation_strategy'] = 'adaptive_hybrid'
    with pytest.raises(ValueError): modes.paired_summary(plan, states, docs)


def test_speed_test_waits_for_native_confirmation_after_acceptance(monkeypatch):
    plan, states, docs = pair_fixture()
    row = states['tolerance']['runs'][0]
    row['qualification'] = {'passed': True, 'code_review': 'accepted', 'candidate_sha256': 'candidate'}
    doc = docs['tolerance-a']; doc['best_correct'] = {'sha256': 'candidate'}
    doc['attempts'][-1]['feedback'] = {'decision': {'eligible': True}}
    monkeypatch.setattr(modes, 'original_confirmation', lambda d, q: None)
    monkeypatch.setattr(modes, 'qualified_revision', lambda d, q: True if q.get('code_review') == 'accepted' else None)
    result = modes.paired_summary(plan, states, docs)
    assert result['complete'] and result['records']['tolerance']['a']['speed_pending']
    assert [t['endpoint'] for t in result['tests']] == ['accepted']


def test_numeric_acceptance_requires_checked_revision_and_contract_hash():
    from Backend.candidate_patch import digest
    plan, states, docs = pair_fixture()
    row = states['tolerance']['runs'][0]; doc = docs['tolerance-a']; sha = digest('recorded candidate')
    doc['numerical_contract']['sha256'] = 'numeric'
    row['qualification'] = {'passed': True, 'code_review': 'accepted', 'candidate_sha256': sha,
                            'numerical_contract_sha256': 'numeric'}
    doc['best_correct'] = {'sha256': sha}
    doc['attempts'] = [{'status': 'validated', 'checked_revision': 1,
        'revisions': [{'number': 1, 'code': 'recorded candidate', 'sha256': sha}],
        'feedback': {'validation_passed': True, 'simd_transformation_decision': {'eligible': True}}}]
    assert modes.arm_record(row, doc, 'tolerance')['accepted']
    row['qualification']['numerical_contract_sha256'] = 'other'
    assert not modes.arm_record(row, doc, 'tolerance')['accepted']
    row['qualification']['numerical_contract_sha256'] = 'numeric'
    doc['attempts'][0]['checked_revision'] = 2
    assert not modes.arm_record(row, doc, 'tolerance')['accepted']


def test_new_strict_control_reserves_budget_in_both_modes_without_duplicate_primary_ids(tmp_path):
    from types import SimpleNamespace
    from eval.qwen_evidence_study import write
    from Backend.session_budget import request_budget
    root = {'case': 'case', 'session_id': 'strict', 'carried_requests': 1,
            'search_request_limit': 100, 'lifetime_request_limit': 100}
    tol = {**root, 'session_id': 'tolerance', 'carried_requests': 0}
    for folder, row in [(tmp_path, root), (tmp_path/'tolerance', tol),
                        (tmp_path/'mode-compare-strict', {**root, 'session_id': None, 'carried_requests': 0})]:
        folder.mkdir(exist_ok=True)
        write(folder/'run-state.json', {'runs': [row]})
        write(folder/'ablation-state.json', {'runs': []})
    write(tmp_path/'mode-compare-strict/ablation-state.json', {'runs': [{'case': 'case', 'session_id': 'new-control', 'max_attempts': 3}]})
    write(tmp_path/'experiment-registry.json', {'directories': ['tolerance', 'mode-compare-strict']})
    docs = {sid: {'id': sid, 'verification_profile': 'tsvc151_v1', 'max_attempts': 100,
                  'attempts': [{}]*n} for sid, n in [('strict', 20), ('tolerance', 5), ('new-control', 2)]}
    store = SimpleNamespace(get=lambda sid: docs[sid])
    for sid in ['strict', 'tolerance']:
        budget = request_budget(docs[sid], store, tmp_path)
        assert budget['lifetime_spent'] == 28 and budget['reserved_for_controls'] == 1 and budget['remaining'] == 71
    assert request_budget(docs['new-control'], store, tmp_path)['remaining'] == 1


def test_group_report_is_descriptive_and_preserves_overlapping_group_counts():
    row = {'id': 'a', 'primary_requests': 1, 'accepted': True, 'optimization_confirmed': True,
           'groups': ['direct', 'branch'],
           'original_scalar_verified': True, 'new_simd': True, 'heldout_passed': True,
           'qualification': {'code_review': 'accepted'}, 'numerical_error': {'max_abs_error': 0}}
    snap = {'protocol': 'fixed', 'total': 1, 'attempted': 1, 'requests': 1, 'primary_requests': 1,
            'accepted': 1, 'optimization_confirmed': 1, 'numerical_contract': {}, 'cases': [row],
            'groups': [{'group': g, 'functions': 1, 'attempted': 1, 'heldout_passed': 1,
                        'accepted': 1, 'new_simd': 1, 'confirmed_speed': 99} for g in ('direct', 'branch')]}
    result = reports.summarize({'strict': snap, 'tolerance': copy.deepcopy(snap)})
    assert len(result['modes']['strict']['groups']) == 2
    assert result['modes']['strict']['total'] == 1
    assert all(g['confirmed_speed'] == 1 for g in result['modes']['strict']['groups'])
    assert not result['causal_mode_effect_established']
    assert 'Группы пересекаются' in reports.render(result)
