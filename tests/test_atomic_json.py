import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from Backend.atomic_json import write_json


def windows_lock():
    error=PermissionError('file held by reader');error.winerror=5
    return error


def test_reader_sharing_lock_retries_complete_snapshot(tmp_path,monkeypatch):
    import Backend.atomic_json as module
    original=module.os.replace;calls=[]
    def replace(src,dst):
        calls.append(src)
        assert json.loads(src.read_text(encoding='utf-8'))=={'new':'Данные'}
        if len(calls)<3:raise windows_lock()
        original(src,dst)
    monkeypatch.setattr(module.os,'replace',replace);monkeypatch.setattr(module.time,'sleep',lambda _:None)
    path=tmp_path/'state.json';path.write_text('{"old":1}')
    write_json(path,{'new':'Данные'})
    assert len(calls)==3
    assert json.loads(path.read_text(encoding='utf-8'))=={'new':'Данные'}
    assert list(tmp_path.glob('.*.tmp'))==[]


def test_exhausted_retries_preserve_old_state_and_raise(tmp_path,monkeypatch):
    import Backend.atomic_json as module
    calls=[]
    def blocked(src,dst):calls.append(src);raise windows_lock()
    monkeypatch.setattr(module.os,'replace',blocked);monkeypatch.setattr(module.time,'sleep',lambda _:None)
    path=tmp_path/'state.json';path.write_text('{"old":1}')
    with pytest.raises(PermissionError):write_json(path,{'new':2})
    assert len(calls)==9 and json.loads(path.read_text())=={'old':1}
    assert list(tmp_path.glob('.*.tmp'))==[]


def test_other_write_error_is_not_hidden_or_retried(tmp_path,monkeypatch):
    import Backend.atomic_json as module
    calls=[]
    def failed(src,dst):calls.append(src);raise OSError('full disk')
    monkeypatch.setattr(module.os,'replace',failed)
    with pytest.raises(OSError,match='full disk'):write_json(tmp_path/'state.json',{})
    assert len(calls)==1


def test_invalid_json_data_never_changes_the_previous_file(tmp_path):
    path=tmp_path/'state.json';path.write_text('{"old":1}')
    with pytest.raises(ValueError):write_json(path,{'new':float('nan')})
    assert path.read_text()=='{"old":1}' and len(list(tmp_path.iterdir()))==1


def test_parallel_writers_use_distinct_temporary_files(tmp_path,monkeypatch):
    import Backend.atomic_json as module
    original=module.os.replace;paths=[]
    def replace(src,dst):paths.append(src);original(src,dst)
    monkeypatch.setattr(module.os,'replace',replace)
    path=tmp_path/'state.json';values=[{'writer':i,'payload':'x'*5000} for i in range(12)]
    with ThreadPoolExecutor(max_workers=4) as executor:list(executor.map(lambda v:write_json(path,v),values))
    assert len(set(paths))==12 and json.loads(path.read_text()) in values
    assert list(tmp_path.glob('.*.tmp'))==[]
