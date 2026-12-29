import copy
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from Backend.session_store import SessionStore,SessionConflict
from Backend import tsvc_commands
from Backend.session_budget import request_budget


def test_durable_command_is_idempotent_and_conflicting_key_is_rejected(tmp_path):
    store=SessionStore(tmp_path/'s.sqlite')
    first=tsvc_commands.submit(store,'tolerance','start','command-key')
    assert tsvc_commands.submit(store,'tolerance','start','command-key')==first
    with pytest.raises(SessionConflict):tsvc_commands.submit(store,'strict','start','command-key')
    assert len(tsvc_commands.pending(SessionStore(tmp_path/'s.sqlite')))==1
    applied=tsvc_commands.acknowledge(store,first['seq'],{'active_mode':'tolerance','paused':False})
    assert applied['status']=='applied' and not tsvc_commands.pending(store)


def test_ui_commands_preserve_both_cursors_and_pause_skips_visits(tmp_path):
    control=importlib.import_module('work.tsvc151-20261011.experiment_control')
    (tmp_path/'tolerance').mkdir()
    cursor={'round':5,'case_index':12,'starting_attempts':None}
    for folder in (tmp_path,tmp_path/'tolerance'):
        (folder/'run-state.json').write_text(json.dumps({'cursor':cursor,'runs':[]}))
    store=SessionStore(tmp_path/'s.sqlite')
    class API:
        def request(self,route,payload=None):
            if payload:return tsvc_commands.acknowledge(store,int(route.split('/')[-2]),payload['result'])
            return {'commands':tsvc_commands.pending(store)}
    tsvc_commands.submit(store,'tolerance','pause','pause-key')
    state=control.process_commands(API(),tmp_path)
    calls=[];run=SimpleNamespace(OUT=tmp_path,main=lambda **kwargs:calls.append(kwargs))
    control.primary_visit(run,state,tmp_path);assert not calls and state['paused']
    tsvc_commands.submit(store,'tolerance','resume','resume-key')
    state=control.process_commands(API(),tmp_path);control.primary_visit(run,state,tmp_path)
    assert len(calls)==1 and run.OUT==tmp_path and not state['paused']
    assert all(json.loads((folder/'run-state.json').read_text())['cursor']==cursor for folder in (tmp_path,tmp_path/'tolerance'))


def test_both_modes_and_every_control_share_the_remaining_hundred(tmp_path):
    (tmp_path/'tolerance').mkdir()
    primary={'case':'x','session_id':'strict','carried_requests':2,'search_request_limit':100,'lifetime_request_limit':100}
    second={**primary,'session_id':'tolerance','carried_requests':0}
    arm={'case':'x','session_id':'control','max_attempts':3}
    write=lambda path,value:path.write_text(json.dumps(value))
    write(tmp_path/'run-state.json',{'runs':[primary]});write(tmp_path/'ablation-state.json',{'runs':[arm]})
    write(tmp_path/'experiment-registry.json',{'directories':['tolerance']})
    write(tmp_path/'tolerance/run-state.json',{'runs':[second]});write(tmp_path/'tolerance/ablation-state.json',{'runs':[]})
    docs={sid:{'id':sid,'max_attempts':100,'verification_profile':'tsvc151_v1','attempts':[{}]*n}
          for sid,n in [('strict',50),('tolerance',44),('control',3)]}
    store=SimpleNamespace(get=lambda sid:docs[sid])
    for mode in ('strict','tolerance'):
        result=request_budget(docs[mode],store,tmp_path)
        assert result['lifetime_spent']==99 and result['remaining']==1
    docs['tolerance']['attempts'].append({})
    assert request_budget(docs['strict'],store,tmp_path)['remaining']==0
    # A missing registered history cannot authorize another query.
    (tmp_path/'tolerance/run-state.json').write_text('{')
    assert request_budget(docs['strict'],store,tmp_path)['reason']=='budget_history_unavailable'


def test_study_command_routes_validate_mode_and_use_durable_queue(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from Backend.tsvc_dashboard import install_tsvc_routes
    store=SessionStore(tmp_path/'s.sqlite');service=SimpleNamespace(store=store)
    app=FastAPI();install_tsvc_routes(app,lambda:service)
    client=TestClient(app)
    response=client.post('/api/tsvc151/control',json={'mode':'tolerance','action':'start','request_key':'start-key'})
    assert response.status_code==202 and response.json()['status']=='queued'
    assert len(client.get('/api/tsvc151/commands').json()['commands'])==1
    assert client.post('/api/tsvc151/control',json={'mode':'bad','action':'start','request_key':'bad-key'}).status_code==422


def test_fixed_old_comparison_finishes_before_new_tolerance_controls(tmp_path):
    control=importlib.import_module('work.tsvc151-20261011.experiment_control')
    calls=[];module=SimpleNamespace(OUT=tmp_path,main=lambda **kw:calls.append(module.OUT))
    state={'active_mode':'tolerance','paused':False}
    (tmp_path/'paired-results.json').write_text(json.dumps({'completed_arms':39,'total_arms':40}))
    control.control_visit(module,state,tmp_path)
    assert calls==[tmp_path]
    (tmp_path/'paired-results.json').write_text(json.dumps({'completed_arms':40,'total_arms':40}))
    control.control_visit(module,state,tmp_path)
    assert calls[-1]==tmp_path/'tolerance' and module.OUT==tmp_path


def test_unstarted_control_reservations_are_released_after_completion(tmp_path):
    (tmp_path/'tolerance').mkdir()
    primary={'case':'x','session_id':'p','carried_requests':0,'search_request_limit':100,'lifetime_request_limit':100}
    second={**primary,'session_id':None}
    arm={'case':'x','session_id':None,'max_attempts':3,'finished':False}
    write=lambda path,value:path.write_text(json.dumps(value))
    write(tmp_path/'run-state.json',{'runs':[primary]});write(tmp_path/'ablation-state.json',{'runs':[]})
    write(tmp_path/'tolerance/run-state.json',{'runs':[second]});write(tmp_path/'tolerance/ablation-state.json',{'runs':[arm]})
    write(tmp_path/'experiment-registry.json',{'directories':['tolerance']})
    doc={'id':'p','max_attempts':100,'verification_profile':'tsvc151_v1','attempts':[{}]*97}
    store=SimpleNamespace(get=lambda sid:doc)
    budget=request_budget(doc,store,tmp_path)
    assert budget['remaining']==0 and budget['reserved_for_controls']==3 and budget['lifetime_spent']==97
    arm['finished']=True;write(tmp_path/'tolerance/ablation-state.json',{'runs':[arm]})
    assert request_budget(doc,store,tmp_path)['remaining']==3
