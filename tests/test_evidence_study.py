import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from Backend.app import create_app
from Backend.candidate_patch import digest
from Backend.config import Settings
from Backend.evidence_study import PROFILES, matrix_geometry, preview
from Backend.generation_client import GenerationClient
from Backend.loop_evidence import generation_prompt
from Backend.session_service import SessionService
from Backend.session_store import SessionConflict
from eval.qwen_evidence_study import clean_source, prepare, run, schedule, session_outcome, summarize, write

SOURCE = 'void f(double* a,const double* b,int n){for(int i=0;i<n;++i)a[i]=b[i];}'


@pytest.fixture
def session():
    code = SOURCE.replace('a[i]=b[i]', 'a[i]=b[i]+1')
    return {'source': SOURCE, 'source_sha256': digest(SOURCE), 'selected_loop': 'loop_1',
        'revision': 4, 'max_attempts': 20, 'study_seed': 1001, 'status':'checked',
        'harness_contract': {'signature': ['f'], 'size_domain': 'n>=0',
            'floating_point_policy': 'exact', 'generation_guidance': 'SECRET_REPAIR_ADVICE'},
        'analysis': {'metrics': [{'name': 'ops', 'value': 2}], 'issues': [
            {'category_id': 'MATRIX_RESTRUCTURE', 'recommendation': 'STATIC_RECOMMENDATION'},
            {'category_id': 'PAR_FOR_01', 'recommendation': '#pragma omp parallel for'}]},
        'evidence': {'loops': [{'id': 'loop_1', 'function': 'f', 'line': 1, 'induction': 'i',
            'step': 1, 'accesses': [], 'dependencies': [], 'egunov': {'SPV': 1.7}}],
            'egunov': {'U': None}},
        'baseline': {'compiler_feedback': {'gcc_cost_models': [{'line':1,'SPV':1.7}]}},
        'attempts': [{'number': 1, 'status': 'checked', 'checked_revision': 1,
            'revisions': [{'number':1,'sha256':digest(code),'code':code,'origin':'qwen'}],
            'feedback': {'validation_passed':False, 'failure_stage':'sanitizer',
                'execution_failure': {'kind':'out_of_bounds','tool':'ASan','arguments':['COUNTEREXAMPLE_ONLY'],
                    'raw_log':'VERY_LARGE_LOG'},
                'repair_guidance': 'SECRET_REPAIR_ADVICE'}}]}


@pytest.mark.parametrize('profile', PROFILES)
def test_information_arms_only_include_their_factors(session, profile):
    _, metrics, recommendations, counterexample = PROFILES[profile]
    session['evidence_profile'] = profile
    prompt = generation_prompt(session)
    data = GenerationClient.prompt_data(prompt)
    assert ('METRICS' in data) == metrics
    assert ('RECOMMENDATIONS' in data) == recommendations
    assert ('COUNTEREXAMPLE_ONLY' in prompt) == counterexample
    assert ('STATIC_RECOMMENDATION' in prompt) == recommendations
    assert 'SECRET_REPAIR_ADVICE' not in prompt
    assert 'VERY_LARGE_LOG' not in prompt and '#pragma' not in prompt
    assert GenerationClient.request_parameters(prompt) == {'temperature': .15, 'seed':1002}
    assert GenerationClient.system_prompt(prompt) == GenerationClient.system_prompt(generation_prompt({**session,'evidence_profile':'standard'}))
    if metrics and not profile.startswith('adaptive_'):
        assert data['METRICS']['loops'][0]['egunov']['SPV'] == 1.7
    if profile.startswith('adaptive_'):
        assert 'egunov' not in data['METRICS']['loops'][0]


def test_stale_revision_does_not_receive_old_counterexample(session):
    session['attempts'][0]['revisions'].append({'number':2,'code':SOURCE,'sha256':digest(SOURCE),'origin':'manual'})
    result = preview(session, 'metrics_counterexample')
    assert 'COUNTEREXAMPLE_ONLY' not in result['prompt']


def test_optimized_only_failure_carries_numeric_counterexample(session):
    session['attempts'][0]['feedback'] = {'validation_passed':False, 'failure_stage':'correctness',
        'results':[{'config':'GCC -O3','valid':False,'cases':[{'case_id':'tail', 'arguments':['3'],
            'valid':False,'mismatches':1,'counterexample':{'first_expected':'5','first_actual':'0'}}]}]}
    result = preview(session,'code_counterexample')
    data = GenerationClient.prompt_data(result['prompt'])
    case = data['PREVIOUS_CANDIDATE']['feedback']['failed_cases'][0]
    assert case['counterexample'] == {'first_expected':'5','first_actual':'0'}
    assert case['arguments'] == ['3']
    assert 'first_expected' not in preview(session,'code_summary')['prompt']


def test_duplicate_inherits_feedback_for_identical_checked_code(session):
    previous = session['attempts'][0]
    session['attempts'].append({'number':2,'status':'duplicate','revisions':copy.deepcopy(previous['revisions'])})
    assert 'COUNTEREXAMPLE_ONLY' in preview(session,'code_counterexample')['prompt']


def test_experiment_rejects_changed_output_strategy(session):
    session['evidence_profile'] = 'metrics_summary'
    for kwargs in ({'user_note':'use rows'}, {'patch':True}, {'base_attempt':1}):
        with pytest.raises(ValueError):
            generation_prompt(session, **kwargs)


class NeverModel:
    def check_context(self, *args):
        pytest.fail('Preview must not call tokenizer')
    def generate(self, *args):
        pytest.fail('Preview must not call Qwen')


class Baseline:
    def generated(self, *args, **kwargs):
        return {'validation_passed':True}


@pytest.fixture
def service(tmp_path, monkeypatch):
    service = SessionService(Settings(session_db_path=tmp_path/'s.sqlite3'),
        lambda source: {'metrics': [], 'issues': []}, client=NeverModel(), queue=Baseline())
    monkeypatch.setattr(service, 'start', lambda: None)
    return service


def test_preview_api_is_read_only_and_keeps_attempt_budget(service):
    api = TestClient(create_app(service.settings, session_service=service))
    payload = {'code':SOURCE,'request_key':'profile-create','evidence_profile':'metrics_summary','study_seed':1001}
    created = api.post('/api/sessions',json=payload).json()
    assert service.process_one()
    before = service.store.get(created['id'])
    for profile in PROFILES:
        reply = api.get(f'/api/sessions/{created["id"]}/prompt-preview?profile={profile}')
        assert reply.status_code == 200
        assert reply.json()['model_request_sent'] is False
    assert service.store.get(created['id']) == before
    assert api.post('/api/sessions',json={**payload,'study_seed':1002}).status_code == 409
    assert api.get(f'/api/sessions/{created["id"]}/prompt-preview?profile=bad').status_code == 422


def test_study_service_refuses_manual_prompt_confounds(service):
    created = service.create(SOURCE,20,evidence_profile='code_summary',study_seed=42)
    service.process_one()
    for kwargs in ({'note':'extra'}, {'repair_mode':'patch'}, {'base_attempt':1}):
        with pytest.raises(SessionConflict):
            service.generate(created['id'],'confound-key',**kwargs)


def test_manual_rejection_marks_study_intervention(service):
    created = service.create(SOURCE,20,evidence_profile='code_summary',study_seed=42)
    service.process_one()
    service.store.mutate(created['id'],lambda d:d['attempts'].append({'number':1,'status':'awaiting_review',
        'revisions':[service._revision(SOURCE,SOURCE,'qwen')]}))
    doc = service.review(created['id'],{'action':'reject','attempt':1,'revision':1,'note':'manual'},'reject-study')
    assert doc['study_deviations'][0]['action'] == 'reject'
    assert session_outcome(doc)['manual_intervention'] is True


def test_corpus_sources_are_self_contained_without_answer_annotations():
    corpus = json.loads(Path('eval/evidence_study/corpus.json').read_text(encoding='utf-8'))
    from Backend.candidate_patch import harness_contract, validate_candidate
    for case in corpus['cases']:
        source = clean_source(case['source'])
        assert source.lstrip().startswith(('void ', 'double ', 'int '))
        assert '// ' not in source and 'Ожидание' not in source
        harness_contract(source)
        validate_candidate(source,source)


def test_balanced_schedule_pairs_seeds_and_excludes_development():
    cases = [{'id':'a','split':'evaluation','family':'f'}, {'id':'b','split':'development','family':'g'}]
    runs = schedule(cases)
    assert len(runs) == 3 * len(PROFILES) and all(r['case'] == 'a' for r in runs)
    assert runs == schedule(cases)
    for seed in (1001,1002,1003):
        assert {r['profile'] for r in runs if r['seed'] == seed} == set(PROFILES)


def test_geometry_uses_original_roles_and_keeps_runtime_values_unknown():
    from Backend.candidate_patch import harness_contract
    source = Path('examples/e47_column_major_rows.cpp').read_text(encoding='utf-8')
    contract = harness_contract(source.replace('lda','pitch').replace('start','begin'))
    geometry = matrix_geometry(contract)
    assert geometry['leading_dimension'] == {'parameter':'pitch','runtime_value':None}
    assert geometry['matrix_stride_elements'] == {'row_iteration':1,'column_iteration':'pitch'}
    assert geometry['matrix_first_element_index'] == 'begin * pitch'
    assert geometry['pointer_alignment_modulo_32'] is None and geometry['block_scheme'] is None


def test_run_refuses_inference_before_any_network_call(tmp_path):
    class NoNetwork:
        def request(self,*args):
            pytest.fail('Guard must run before network access')
    with pytest.raises(ValueError,match='disabled'):
        run(NoNetwork(), tmp_path)


def test_prepare_only_creates_baselines_and_previews(session, tmp_path):
    from urllib.parse import parse_qs, urlsplit
    session.update(id='baseline-only', active_job=None, status='ready', attempts=[], baseline={'validation_passed':True})
    calls = []
    class PreparationAPI:
        def request(self, route, payload=None):
            calls.append((route, payload))
            if route == '/api/sessions':
                assert payload.get('evidence_profile','standard') == 'standard'
                session.update(source=payload['code'],source_sha256=digest(payload['code']))
                return session
            if '/prompt-preview?' in route:
                profile = parse_qs(urlsplit(route).query)['profile'][0]
                return {**preview(session,profile), 'runtime':{'model':'fake-no-inference'}}
            assert route == '/api/sessions/baseline-only'
            return session
    manifest = tmp_path/'corpus.json'
    write(manifest,{'cases':[{'id':'copy','source':'examples/e01_copy.cpp','split':'evaluation','family':'copy'}]})
    plan = prepare(PreparationAPI(),tmp_path/'output',corpus=manifest)
    assert plan['model_requests'] == 0 and len(plan['runs']) == 3 * len(PROFILES)
    assert all('/attempts' not in route and '/control' not in route for route,_ in calls)


def test_diagnostic_factor_does_not_hide_performance_from_control_arm(session):
    session['attempts'][0]['feedback']['results'] = [{'config':'GCC -O3','valid':False,'speedup':.7}]
    left = GenerationClient.prompt_data(preview(session,'code_summary')['prompt'])['PREVIOUS_CANDIDATE']['feedback']
    right = GenerationClient.prompt_data(preview(session,'code_counterexample')['prompt'])['PREVIOUS_CANDIDATE']['feedback']
    assert left['results'] == right['results']


def test_empty_report_has_unknown_fractions_instead_of_fabricated_failures(tmp_path):
    write(tmp_path/'plan.json',{'runs':schedule([{'id':'a','split':'evaluation','family':'f'}])})
    report = summarize(tmp_path)
    assert report['model_calls'] == 0 and report['finished_runs'] == 0
    assert all(v['correct_fraction'] is None for v in report['profiles'].values())
    assert all(v['delta_correct_fraction'] is None for v in report['paired_contrasts'])


@pytest.mark.parametrize('runtime_changed',[False,True])
def test_future_run_orchestration_with_fake_api_checks_runtime_before_auto(tmp_path,runtime_changed):
    from Backend.evidence_study import PROTOCOL, implementation_hash
    case_dir = tmp_path/'cases'/'a'
    case_dir.mkdir(parents=True)
    (case_dir/'source.cpp').write_text(SOURCE,encoding='utf-8')
    plan = {'protocol':PROTOCOL,'profiles':list(PROFILES),'implementation_sha256':implementation_hash(),
        'runtime':{'model':'fake-no-inference'},'max_attempts':20,
        'cases':[{'id':'a','source_sha256':digest(SOURCE)}],
        'runs':[{'id':'a-run','case':'a','family':'copy','profile':'code_summary','seed':1001,'status':'not_run'}]}
    write(tmp_path/'plan.json',plan)
    controls = []
    doc = {'id':'fake-session','status':'ready','mode':'step','attempts':[], 'active_job':None}
    class NoInferenceAPI:
        def request(self,route,payload=None):
            if route == '/api/sessions':
                assert payload['evidence_profile'] == 'code_summary' and payload['study_seed'] == 1001
                return doc
            if '/prompt-preview?' in route:
                return {'runtime':{'model':'changed' if runtime_changed else 'fake-no-inference'},
                    'implementation_sha256':implementation_hash()}
            if route.endswith('/control'):
                controls.append(payload)
                doc.update(status='completed',mode='step')
                return doc
            assert route == '/api/sessions/fake-session'
            return doc
    if runtime_changed:
        with pytest.raises(ValueError,match='Runtime'):
            run(NoInferenceAPI(),tmp_path,allow_model_requests=True,limit_runs=1)
        assert controls == []
    else:
        run(NoInferenceAPI(),tmp_path,allow_model_requests=True,limit_runs=1)
        assert len(controls) == 1 and controls[0]['action'] == 'auto'
        assert json.loads((tmp_path/'summary.json').read_text(encoding='utf-8'))['finished_runs'] == 1


def test_outcome_does_not_count_old_pass_after_manual_edit(session):
    session['attempts'][0]['feedback']['validation_passed'] = True
    assert session_outcome(session)['correct'] is True
    session['attempts'][0]['revisions'].append({'number':2,'origin':'manual'})
    outcome = session_outcome(session)
    assert outcome['correct'] is False and outcome['manual_edits'] is True


@pytest.mark.parametrize('stage,expected', [
    (None, 'initial'), ('sanitizer', 'memory_failure'),
    ('sanitizer_correctness', 'semantic_failure'), ('correctness', 'semantic_failure'),
    ('compile', 'compile_failure'),
])
def test_adaptive_context_selects_evidence_for_observed_stage(session, stage, expected):
    session['attempts'][0]['feedback']['failure_stage'] = stage
    data = GenerationClient.prompt_data(preview(session, 'adaptive_metrics_counterexample')['prompt'])
    metrics = data['METRICS']
    assert metrics['selection']['phase'] == expected
    assert ('compiler_baseline' in metrics) == (expected == 'initial')
    assert 'accesses' in metrics['loops'][0]
    assert 'dependencies' in metrics['loops'][0]
    assert data['SOURCE'] == SOURCE
    assert data['PREVIOUS_CANDIDATE']['candidate'] == session['attempts'][0]['revisions'][0]['code']
    assert 'RECOMMENDATIONS' not in data and 'SECRET_REPAIR_ADVICE' not in json.dumps(data)


@pytest.mark.parametrize('profile', PROFILES)
def test_all_arms_have_common_semantic_constraints(session, profile):
    contract = GenerationClient.prompt_data(preview(session, profile)['prompt'])['CONTRACT']
    assert 'overlapping' in contract['alias_policy'] and 'const' in contract['alias_policy']
    assert 'loop-carried' in contract['order_policy'] and 'FMA' in contract['order_policy']
    assert 'padding' in contract['memory_policy']
    assert contract['floating_point_policy'] == 'exact'
    assert 'generation_guidance' not in contract and 'layout' not in contract


def test_instrumented_numeric_failure_is_in_common_failed_cases(session):
    from Backend.evidence_study import diagnostic_feedback
    failure = {'validation_passed':False, 'failure_stage':'sanitizer_correctness',
        'sanitizers':[{'config':'GCC ASan','valid':False,'cases':[{'case_id':'overlap',
            'valid':False, 'replay':{'parameters':{'n':'9'}},
            'counterexample':{'first_buffer':'a','first_index':'2'}}]}], 'results':[]}
    compact = diagnostic_feedback(failure)
    assert compact['failed_cases'][0]['case_id'] == 'overlap'
    assert compact['failed_cases'][0]['replay']['parameters']['n'] == '9'
    assert compact['execution_failure'] is None


def test_adaptive_context_uses_source_arrays_and_preserves_unknowns(session):
    from Backend.context_selection import select_context
    metrics = {'loops': [
        {'id':'chosen','line':1,'accesses':[{'variable':'x'}]},
        {'id':'related','line':2,'accesses':[{'variable':'x'}]},
        {'id':'unrelated','line':3,'accesses':[{'variable':'z'}]},
    ], 'loop_count':3, 'unknowns':{'alignment':None}, 'memory_geometry':{'layout':'unknown'},
    'compiler_baseline':{'gcc_cost_models':[{'line':1,'SPV':1.2},{'line':3,'SPV':9.0}]}}
    selected = select_context(metrics, 'chosen', {'validation_passed':True})
    assert selected['selection']['phase'] == 'performance'
    assert selected['selection']['included_loop_ids'] == ['chosen','related']
    assert selected['selection']['omitted_loop_count'] == 1
    assert selected['unknowns']['alignment'] is None
    assert selected['compiler_baseline']['gcc_cost_models'] == [{'line':1,'SPV':1.2}]
    assert len(metrics['loops']) == 3
    with pytest.raises(ValueError, match='missing'):
        select_context(metrics, 'absent')


def test_pilot_schedule_is_balanced_for_selected_profiles():
    profiles = ['code_counterexample','metrics_counterexample','adaptive_metrics_counterexample']
    cases = [{'id':name,'family':name,'split':'evaluation'} for name in ('a','b','c')]
    runs = schedule(cases, repeats=1, profiles=profiles)
    assert len(runs) == 9 and {r['seed'] for r in runs} == {1001}
    for case in cases:
        assert {r['profile'] for r in runs if r['case'] == case['id']} == set(profiles)


def test_source_copy_is_separate_from_failed_or_verified_transformation(session):
    attempt = session['attempts'][0]
    attempt.update(status='duplicate', checked_revision=None, feedback=None,
                   duplicate_match={'reason':'same_as_source'})
    attempt['revisions'][0]['code'] = SOURCE
    outcome = session_outcome(session)
    assert outcome['source_returned'] is True
    assert outcome['source_return_attempts'] == [1]
    assert outcome['correctness_outcome'] == 'source_return_only'
    assert outcome['correct_transformation'] is False and outcome['correct'] is False
    assert outcome['performance_vs_compiler_baseline'] == []
    assert outcome['performance_evaluated'] is False


def test_correct_transformation_does_not_imply_acceleration(session):
    session['baseline']['compiler_feedback']['packed_simd_present'] = True
    session['attempts'][0]['feedback'] = {
        'validation_passed':True, 'decision':{'eligible':False,'reason':'no_gain'},
        'results':[{'config':'GCC -O3','valid':True,'speedup':0.97,'speedup_ci_low':0.95,
                    'speedup_ci_high':0.99,'speedup_cv':0.02,'sample_count':15}]}
    outcome = session_outcome(session)
    assert outcome['correct_transformation'] is True
    assert outcome['baseline_simd_present'] is True
    assert outcome['confirmed_acceleration'] is False
    assert outcome['performance_evaluated'] is True
    measurement = outcome['performance_vs_compiler_baseline'][0]['measurements'][0]
    assert measurement['speedup'] == 0.97 and measurement['speedup_ci_low'] == 0.95


def test_pair_summary_reports_correctness_and_source_returns_separately(session, tmp_path):
    profiles = ['code_counterexample','metrics_counterexample']
    write(tmp_path/'plan.json', {'protocol':'paired-test','profiles':profiles,'max_attempts':3,
          'runs':[{'profile':p} for p in profiles]})
    rows = []
    for profile in profiles:
        doc = copy.deepcopy(session)
        row_id = 'kernel--' + profile
        if profile == 'code_counterexample':
            doc['attempts'][0].update(status='duplicate', checked_revision=None, feedback=None,
                                      duplicate_match={'reason':'same_as_source'})
        else:
            doc['attempts'][0]['feedback']['validation_passed'] = True
        write(tmp_path/'runs'/row_id/'session.json', doc)
        rows.append({'id':row_id,'case':'kernel','family':'f','seed':1001,'profile':profile,'status':'finished'})
    write(tmp_path/'run-state.json', {'runs':rows})
    report = summarize(tmp_path)
    contrast = next(p for p in report['paired_contrasts'] if p['from']=='code_counterexample' and p['to']=='metrics_counterexample')
    assert contrast['paired_runs'] == 1 and contrast['delta_correct_transformation_fraction'] == 1
    assert contrast['delta_source_return_fraction'] == -1
    assert set(report['profiles']['metrics_counterexample']['success_by_attempt']) == {'1','3'}
    assert 'correct_transformation' in report['outcome_definitions']
    assert report['profiles']['code_counterexample']['confirmed_fraction_among_correct_transformations'] is None
    assert report['profiles']['metrics_counterexample']['performance_evaluated_runs'] == 0
