import importlib
from types import SimpleNamespace

import pytest


def test_single_writer_publishes_confirmations_after_both_visits(tmp_path,monkeypatch):
    pipeline=importlib.import_module('work.tsvc151-20261011.pipeline')
    calls=[]
    def visit(name):
        return SimpleNamespace(main=lambda max_visits: calls.append((name,max_visits)))
    modules={'run':visit('primary'),'ablation':visit('control'),
             'report_comparison':SimpleNamespace(main=lambda:calls.append(('paired_report',0))),
             'storage_confirmation_report':SimpleNamespace(main=lambda:calls.append(('storage_report',0))),
             'progress_reports':SimpleNamespace(
                 main=lambda:calls.append(('group_mode_report',0)))}
    monkeypatch.setattr(pipeline.importlib,'import_module',lambda name:modules[name.rsplit('.',1)[-1]])
    monkeypatch.setattr(pipeline,'read',lambda path:{'cursor':{'round':2},'runs':[]})
    monkeypatch.setattr(pipeline,'work_available',lambda:False)
    monkeypatch.setattr(pipeline,'OUT',tmp_path)
    monkeypatch.setattr(pipeline,'_phase_errors',{})
    def finish(seconds):raise KeyboardInterrupt()
    monkeypatch.setattr(pipeline.time,'sleep',finish)
    with pytest.raises(KeyboardInterrupt):pipeline.main()
    assert calls==[('primary',1),('control',1),('paired_report',0),
                   ('storage_report',0),('group_mode_report',0)]
