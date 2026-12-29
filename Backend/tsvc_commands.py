"""Durable UI commands consumed by the same single study writer."""
import json
import time
import os
from pathlib import Path
from .session_store import SessionConflict,encode


def require_compatible_implementation(mode, action):
    """Historical experiments need an explicit version boundary before resuming."""
    folder = os.getenv('TSVC_STUDY_DIR')
    if action == 'pause' or not folder:
        return
    path = Path(folder) / ('tolerance/run-state.json' if mode == 'tolerance'
                           else 'run-state.json')
    try:
        state = json.loads(path.read_text(encoding='utf-8'))
        expected = state['implementation_sha256']
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SessionConflict('Нет закреплённой реализации прогона; '
                              'сначала подготовьте границу версии.') from exc
    from .evidence_study import implementation_hash
    if expected != implementation_hash():
        raise SessionConflict('Сохранённый прогон относится к прежней реализации. '
                              'Продолжение требует явной границы версии без сброса истории.')


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS tsvc_commands (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, request_key TEXT UNIQUE NOT NULL,
        payload TEXT NOT NULL, status TEXT NOT NULL, result TEXT, created REAL NOT NULL)''')


def submit(store,mode,action,key):
    if mode not in {'strict','tolerance'} or action not in {'start','pause','resume'}:
        raise SessionConflict('Неизвестная команда прогона TSVC.')
    payload=encode({'mode':mode,'action':action})
    with store.connection() as db:
        initialize(db);db.execute('BEGIN IMMEDIATE')
        prior=db.execute('SELECT * FROM tsvc_commands WHERE request_key=?',(key,)).fetchone()
        if prior:
            if prior['payload']!=payload:raise SessionConflict('Ключ команды уже использован.')
            return decode(prior)
        cursor=db.execute('INSERT INTO tsvc_commands(request_key,payload,status,created) VALUES(?,?,?,?)',
            (key,payload,'queued',time.time()))
        return decode(db.execute('SELECT * FROM tsvc_commands WHERE seq=?',(cursor.lastrowid,)).fetchone())


def decode(row):
    return {'seq':row['seq'],'request_key':row['request_key'],**json.loads(row['payload']),
        'status':row['status'],'result':json.loads(row['result']) if row['result'] else None,'created':row['created']}


def pending(store):
    with store.connection() as db:
        initialize(db)
        return [decode(row) for row in db.execute("SELECT * FROM tsvc_commands WHERE status='queued' ORDER BY seq")]


def acknowledge(store,seq,result):
    with store.connection() as db:
        initialize(db)
        row=db.execute('SELECT * FROM tsvc_commands WHERE seq=?',(seq,)).fetchone()
        if not row:raise SessionConflict('Команда не найдена.')
        if row['status']=='queued':
            db.execute("UPDATE tsvc_commands SET status=?,result=? WHERE seq=?",
                ('failed' if result.get('error') else 'applied',encode(result),seq))
        return decode(db.execute('SELECT * FROM tsvc_commands WHERE seq=?',(seq,)).fetchone())
