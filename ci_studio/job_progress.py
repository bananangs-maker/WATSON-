"""Ephemeral, observational job activity; never changes the persisted job state.

Existing job polls read a small snapshot. Parallel jobs and parallel source
tracks are isolated; no API calls, database writes or background timers.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock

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
        activity[track_name] = {'track': track_name, 'label': label,
                                **({'period': str(period)} if period is not None else {})}


def has_track(track_name):
    context = _current.get()
    if context is None:
        return False
    job_id, activity = context
    with _lock:
        return _active.get(job_id) is activity and track_name in activity


def snapshot(job_id):
    with _lock:
        return [dict(row) for row in _active.get(job_id, {}).values()]
