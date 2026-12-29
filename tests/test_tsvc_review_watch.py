import importlib
from eval.qwen_evidence_study import read, write


def test_inactive_reviews_apply_at_boundary_without_query_or_cursor_change(tmp_path, monkeypatch):
    watch = importlib.import_module('work.tsvc151-20261011.review_watch')
    write(tmp_path/'plan.json', {'implementation_sha256': 'frozen', 'controller_sha256': {}})
    write(tmp_path/'experiment-registry.json', {'directories': ['tolerance', 'mode-compare-strict']})
    cursor = {'round': 8, 'case_index': 17, 'starting_attempts': 2}
    for folder in [tmp_path, tmp_path/'tolerance', tmp_path/'mode-compare-strict']:
        folder.mkdir(exist_ok=True)
        for name in ('run-state.json', 'ablation-state.json'):
            write(folder/name, {'protocol': 'fixed', 'cursor': cursor,
                'runs': [{'case': 'case', 'requests': 7, 'qualification': {'code_review': 'pending'}}]})
    visits = []
    def apply(rows, api, directory):
        visits.append(directory)
        rows[0]['qualification']['code_review'] = 'accepted'
    monkeypatch.setattr(watch, 'implementation_hash', lambda: 'frozen')
    monkeypatch.setattr(watch, 'sync_reviews', apply)
    watch.synchronize(None, tmp_path)
    assert len(visits) == 6
    for folder in [tmp_path, tmp_path/'tolerance', tmp_path/'mode-compare-strict']:
        for name in ('run-state.json', 'ablation-state.json'):
            state = read(folder/name)
            assert state['cursor'] == cursor and state['runs'][0]['requests'] == 7
            assert state['runs'][0]['qualification']['code_review'] == 'accepted'


def test_unknown_directory_cannot_partially_apply_reviews(tmp_path, monkeypatch):
    import pytest
    watch = importlib.import_module('work.tsvc151-20261011.review_watch')
    write(tmp_path/'plan.json', {'implementation_sha256': 'frozen', 'controller_sha256': {}})
    write(tmp_path/'experiment-registry.json', {'directories': ['../outside']})
    monkeypatch.setattr(watch, 'implementation_hash', lambda: 'frozen')
    monkeypatch.setattr(watch, 'sync_reviews', lambda *args: pytest.fail('Must validate all paths before writes'))
    with pytest.raises(ValueError): watch.synchronize(None, tmp_path)


def test_actual_cycle_applies_reviews_before_serial_primary_and_control_visits(tmp_path,monkeypatch):
    import eval.qwen_evidence_study as evidence
    pipeline = importlib.import_module('work.tsvc151-20261011.pipeline')
    control = importlib.import_module('work.tsvc151-20261011.experiment_control')
    watch = importlib.import_module('work.tsvc151-20261011.review_watch')
    write(tmp_path/'plan.json', {'api_root': 'unused', 'continuous_reviews': True})
    write(tmp_path/'experiment-control.json', {})
    state = {'paused': False, 'active_mode': 'tolerance'}
    calls = []
    monkeypatch.setattr(pipeline,'OUT',tmp_path)
    monkeypatch.setattr(pipeline,'supervised',lambda phase,operation: (operation(),True)[1])
    monkeypatch.setattr(evidence,'API',lambda root: None)
    monkeypatch.setattr(control,'process_commands',lambda *args: state)
    monkeypatch.setattr(watch,'synchronize',lambda *args: calls.append('reviews'))
    monkeypatch.setattr(control,'primary_visit',lambda *args: calls.append('primary'))
    monkeypatch.setattr(control,'control_visit',lambda *args: calls.append('control'))
    assert pipeline.cycle(None,None)
    assert calls == ['reviews','primary','control']
