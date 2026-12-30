"""Ephemeral, observational job activity; never changes the persisted job state.

Existing job polls read a small snapshot. Parallel jobs and parallel source
tracks are isolated; no API calls, database writes or background timers.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic

_lock = Lock()
_active = {}
_current = ContextVar('argos_job_activity', default=None)


@contextmanager
def track(job_id):
    # Identity check prevents an old worker from publishing to a reused ID.
    activity = {}
    with _lock:
        _active[job_id] = activity
    token = _current.set((job_id, activity))
    try:
        yield
    finally:
        _current.reset(token)
        with _lock:
            if _active.get(job_id) is activity:
                _active.pop(job_id, None)


def step(track_name, label, *, period=None, replace=False):
    context = _current.get()
    if context is None:
        return
    job_id, activity = context
    with _lock:
        if _active.get(job_id) is not activity:
            return
        if replace:
            activity.clear()
        if track_name != 'operation':
            activity.pop('operation', None)
        row = {'track': track_name, 'label': label, 'updated': monotonic(),
               **({'period': str(period)} if period is not None else {})}
        old=activity.get(track_name)
        if old and (old['label'],old.get('period'))==(row['label'],row.get('period')):return
        if old:
            row['history']=[*old.get('history',[]),{key:old[key] for key in ('label','period') if key in old}][-6:]
        activity[track_name]=row

def detail(label, *, period=None, tracks=('financial','business','narrative','deep','market','production','debt')):
    for name in tracks:
        if has_track(name):
            step(name,label,period=period)
            return


def has_track(track_name):
    context = _current.get()
    if context is None:
        return False
    job_id, activity = context
    with _lock:
        return _active.get(job_id) is activity and track_name in activity


def snapshot(job_id):
    with _lock:
        return [dict(row)|({'history':[dict(item) for item in row['history']]} if 'history' in row else {}) for row in _active.get(job_id, {}).values()]
