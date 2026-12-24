"""Small per-account receipts between local recording storage and sheet ingestion.

Only a real upload creates a receipt. Never discover work by globbing old recordings.
The storage lock covers file publication and receipts, never the network or sheet lock.
"""
import contextlib
import datetime
import fcntl
import json
import os
import re
import tempfile
import time

import liftfiles

NAME = re.compile(r'[0-9]{3,5}(-[0-9]{8}-[0-9]{4})?(-[b-h])?')
RETRY_AFTER = 60


def folder():
    state = os.environ.get('SHEET_STATE', os.path.join(liftfiles.HERE, 'sheet', 'state'))
    return os.path.join(state, 'uploads')


@contextlib.contextmanager
def locked():
    os.makedirs(folder(), mode=0o700, exist_ok=True)
    with open(os.path.join(folder(), 'lock'), 'a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _path(name):
    if not NAME.fullmatch(name):
        raise ValueError('bad recording name')
    return os.path.join(folder(), name + '.json')


def receipt(name):
    if not NAME.fullmatch(name):
        return None
    try:
        with open(_path(name)) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _write(name, item):
    with tempfile.NamedTemporaryFile(mode='w', dir=folder(), delete=False) as f:
        json.dump(item, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, _path(name))


def accept(n, data, lift_dir=None):
    """Write intent before publishing the binary, including resends with changed answers."""
    h = liftfiles.header(data)
    if liftfiles.is_test(h):
        with locked():
            return liftfiles.store(n, data, lift_dir)
    digest = liftfiles.sha(data)
    start = h['start_epoch'] or time.time()
    label = liftfiles.label(data, h) or {}

    def remember(name):
        old = receipt(name)
        if old and old['sha'] == digest:
            return
        _write(name, dict(sha=digest, at=time.time(), start=start, exercise=label.get('exercise', ''),
                          tries=0, retry=time.time() + RETRY_AFTER))

    with locked():
        return liftfiles.store(n, data, lift_dir, before_publish=remember)


def pending():
    try:
        names = os.listdir(folder())
    except FileNotFoundError:
        return {}
    return {f[:-5]: item for f in names if f.endswith('.json') and (item := receipt(f[:-5]))}


def for_day(day, known):
    rows = []
    for name, item in pending().items():
        if name in known:
            continue
        when = datetime.datetime.fromtimestamp(item['start'])
        if when.date().isoformat() == day:
            rows.append(dict(rec=name, time=when.strftime('%H:%M'), exercise=item['exercise']))
    return sorted(rows, key=lambda x: (x['time'], x['rec']))


def finish(name, item, success):
    if not item:
        return
    with locked():
        current = receipt(name)
        if not current or current['sha'] != item['sha'] or current['at'] != item['at']:
            return  # newer answer or another worker finished
        if success:
            os.unlink(_path(name))
        else:
            current['tries'] += 1
            current['retry'] = time.time() + min(900, RETRY_AFTER * 2 ** min(current['tries'] - 1, 4))
            _write(name, current)


def due():
    now = time.time()
    return [name for name, item in sorted(pending().items(), key=lambda p: p[1]['at']) if item['retry'] <= now]
