#!/usr/bin/env python3


import base64, json, os, re, shutil, subprocess, sys, threading, time
import device_control as DC
import connector as C      # its small helpers (now, clean, _write, account)
import pairing as PR       # the paired sticks and the signature check
import tester as T         # each tester's folder and environment
import runner as R         # (B3) each job run as the tester's own Unix user
import releases as RL      # (stage C) the testers' program offered as an update

HERE = os.path.dirname(os.path.abspath(__file__))
STICK_SERVER = os.path.dirname(HERE)
sys.path.insert(0, STICK_SERVER)
SHEET_PY = os.path.join(STICK_SERVER, 'sheet.py')

P = None                    # the page's module (signin_page.py binds itself here)
ROUTES = ('/stick/pending', '/stick/control', '/stick/lift/up', '/stick/lift/plan', '/stick/lift/profiles', '/stick/update', '/stick/update/file')
UP_MAX = 3 * 1024 * 1024    # as server.py's post_lift
DAY_MAX = 100               # new recordings a day per tester
DISK_MIN = 2 * 1024 ** 3    # as server.py's post_lift
CAPS = {'pending': 600, 'control': 180, 'up': 60, 'plan': 120, 'profiles': 120, 'update': 120, 'file': 600}   # a minute, from everyone
CHECKS_HOUR = 30            # (stage C) update checks a stick an hour
PIECES_HOUR = 400           # (stage C) update pieces a stick an hour (a whole program is about 70)
VIA = 'public'              # how sheet.py's stick-seen.json names this road
_hits = {}
_per_stick = {}             # (stage C) (kind, stick id) -> times in the last hour
_lock = threading.Lock()
_day_lock = threading.Lock()


def log(text):
    P._ready()
    p = P._path('front.log')
    try:
        if os.path.getsize(p) > 512 * 1024:
            os.replace(p, p + '.1')
    except OSError:
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))


def over(kind):
    t = time.time()
    with _lock:
        h = [x for x in _hits.get(kind, []) if t - x < 60]
        _hits[kind] = h
        if len(h) >= CAPS[kind]:
            return True
        h.append(t)
        return False


def _json(h, status, obj):
    PR._json(h, status, obj)


def over_stick(kind, sid, limit):
    """(Stage C) True when this stick has made `limit` calls of this kind in the last hour."""
    t = time.time()
    with _lock:
        h = [x for x in _per_stick.get((kind, sid), []) if t - x < 3600]
        _per_stick[(kind, sid)] = h
        if len(h) >= limit:
            return True
        h.append(t)
        return False


def _query(h):
    return dict(re.findall(r'(?:^|&)([^=&]+)=([^&]*)', h.path.partition('?')[2]))


def _read_up(h):
    """The raw recording (Content-Length, at most UP_MAX), or None after answering."""
    try:
        n = int(h.headers.get('Content-Length', ''))
    except ValueError:
        n = -1
    if n < 0:
        _json(h, 411, {'error': 'Content-Length needed'})
        return None
    if n > UP_MAX:
        h.close_connection = True
        _json(h, 413, {'error': 'too big'})
        return None
    return h.rfile.read(n)


def _tester(h, sid, row):
    """(tester id, the account's sub) for this paired stick, or None after answering 401."""
    acct = C.account(row.get('sub'))
    if not acct:
        log('refused: account gone, stick %s' % sid)
        _json(h, 401, {'error': 'This stick\'s account is no longer in the test.'})
        return None
    tid = T.for_sub(row.get('sub'))
    if not tid or not T.read_config(tid):
        log('refused: no tester folder, stick %s' % sid)
        _json(h, 401, {'error': 'This stick\'s account has no tester folder yet: ask for one.'})
        return None
    return tid, str(row.get('sub'))


def _seen(sid, upload=None):
    def put(rs):
        if rs.get(sid):
            row = rs[sid]
            now = row['last_seen'] = C.now()
            if upload:
                events = DC.recent_uploads(row, now)
                events.append(dict(upload, at=now))
                row['uploads'] = events[-40:]
    PR.change(put)


def _job(tid, sub, job, *args, timeout=90):
    """(B3) a job run as the tester's own user, waited for: (ok, its last line of output). Raises R.Busy."""
    rc, out, err = R.run(tid, job, args, timeout=timeout, sub=sub)
    lines = (out or '').strip().splitlines()
    if rc:
        log('%s for tester %s: exit %d (%s)' % (job, tid, rc, C.clean(R._last(err), 80)))
    return rc == 0 and bool(lines), (lines[-1] if lines else '')


def _count_day(tid):
    """New recordings stored today for this tester (the service's TESTERS_DIR/t-conf/<id>.uploads.json: the day and a
    number; B3: never in the tester's folder, where the tester's user could change it)."""
    p = T._conf('%s.uploads.json' % tid)
    d = P.load(p, {}) or {}
    return p, (d.get('n', 0) if d.get('day') == time.strftime('%Y-%m-%d') else 0)


def up(h):
    raw = _read_up(h)
    if raw is None:
        return
    if over('up'):
        return _json(h, 429, {'error': 'Too many tries just now. Wait a minute.'})
    got = PR.signed(h, raw)
    if got is None:
        return
    sid, row = got
    who = _tester(h, sid, row)
    if who is None:
        return
    tid, sub = who
    q = dict(re.findall(r'(?:^|&)([^=&]+)=([^&]*)', h.path.partition('?')[2]))
    import liftfiles
    try:
        n = int(q.get('n', ''))
    except ValueError:
        n = 0
    if not 0 < n < 100000:
        log('up: %d bytes not stored, stick %s (n is 1 to 99999)' % (len(raw), sid))
        return _json(h, 400, {'error': 'not stored: n is 1 to 99999'})
    try:
        full = shutil.disk_usage(T._t(tid)).free < DISK_MIN
    except OSError:
        full = False
    if full:
        log('refused: disk nearly full, stick %s' % sid)
        return _json(h, 507, {'error': 'The service\'s disk is nearly full: the recording waits on the stick.'})
    with _day_lock:
        p, today = _count_day(tid)
    if today >= DAY_MAX:
        log('refused: %d recordings today already, tester %s' % (today, tid))
        return _json(h, 429, {'error': '%d recordings today already: the rest wait on the stick until tomorrow.'
                                       % DAY_MAX})
    # (B3) stored by the tester's own user: the recording is read and checked there, not in this service
    try:
        rc, out, err = R.run(tid, 'store', [str(n)], stdin=base64.b64encode(raw).decode('ascii'), timeout=60,
                             token=False)
    except R.Busy:
        return _json(h, 503, {'error': 'Busy just now: try again in a minute.'})
    try:
        j = json.loads((out or '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        j = None
    if not isinstance(j, dict):
        log('up: no answer from the store job for tester %s (exit %d, %s)' % (tid, rc, C.clean(R._last(err), 80)))
        return _json(h, 500, {'error': 'could not write'})
    if rc or 'error' in j:
        why = C.clean(str(j.get('error', '')), 60)
        log('up: %d bytes not stored, stick %s (%s)' % (len(raw), sid, why))
        if why.startswith('could not write'):
            return _json(h, 500, {'error': 'could not write'})
        return _json(h, 400, {'error': 'not stored: ' + why})
    name, was = str(j.get('stored', '')), bool(j.get('already'))
    if not re.fullmatch(r'[0-9]{3,5}(-[0-9]{8}-[0-9]{4})?(-[b-h])?', name):
        log('up: the store job answered an odd name for tester %s' % tid)
        return _json(h, 500, {'error': 'could not write'})
    if not was:
        with _day_lock:
            p, today = _count_day(tid)
            P.keep(p, {'day': time.strftime('%Y-%m-%d'), 'n': today + 1})
    # The route is client-reported metadata, never authority or part of the
    # receipt. An old client may use either path. Never guess from link state.
    route = h.headers.get('X-Workout-Route')
    if route not in ('phone', 'wifi'):
        route = 'unknown'
    _seen(sid, dict(recording=name, route=route, duplicate=was))
    log('up: %s stored for tester %s from stick %s, %d bytes%s route=%s' %
        (name, tid, sid, len(raw), ' (already there)' if was else '', route))
    _json(h, 200, {'stored': name, 'bytes': len(raw), 'sha256': liftfiles.sha(raw), 'already': was})
    R.spawn(tid, 'stick-seen', ['lift', '--via', VIA], timeout=60, token=False)
    R.spawn(tid, 'ingest', [name], timeout=600, sub=sub)


def answer(h, what):
    if over(what):
        return _json(h, 429, {'error': 'Too many tries just now. Wait a minute.'})
    got = PR.signed(h, h.path.encode('utf-8'))
    if got is None:
        return
    sid, row = got
    who = _tester(h, sid, row)
    if who is None:
        return
    tid, sub = who

    extra = []
    if what == 'plan':
        # Only the exact, signed targets opt into larger replies. Older sticks
        # accept the server's plan ID even if they drop everything after row 16.
        if h.path in ('/stick/lift/plan?rows=64', '/stick/lift/plan?rows=64&fresh=1'):
            extra.append('--rows=64')
        elif h.path in ('/stick/lift/plan?rows=64&resume=16', '/stick/lift/plan?rows=64&resume=16&fresh=1'):
            extra.append('--resume=16')
        if _query(h).get('fresh') == '1':
            extra.append('--fresh')
    try:
        ok, line = _job(tid, sub, 'stick-' + what, '--via', VIA, *extra)
    except R.Busy:
        return _json(h, 503, {'error': 'Busy just now: try again in a minute.'})
    try:
        out = json.loads(line) if ok else None
    except ValueError:
        out = None
    if not isinstance(out, dict):
        log('%s: not worked out for tester %s (%s)' % (what, tid, C.clean(line, 60)))
        return _json(h, 502, {'error': 'The %s could not be worked out just now.' % what})
    _seen(sid)
    log('%s: answered tester %s, stick %s' % (what, tid, sid))
    _json(h, 200, out)


# ---------------------------------------------------------------------------------------------- updates (stage C)
def _account_ok(h, sid, row):
    if not C.account(row.get('sub')):
        log('refused: account gone, stick %s' % sid)
        _json(h, 401, {'error': 'This stick\'s account is no longer in the test.'})
        return False
    return True


def update(h):
    if over('update'):
        return _json(h, 429, {'error': 'Too many tries just now. Wait a minute.'})
    got = PR.signed(h, h.path.encode('utf-8'))
    if got is None:
        return
    sid, row = got
    if not _account_ok(h, sid, row):
        return
    if over_stick('update', sid, CHECKS_HOUR):
        return _json(h, 429, {'error': 'Too many update checks from this stick this hour.'})
    q = _query(h)
    running = q.get('v', '') if RL.VERSION.fullmatch(q.get('v', '')) else ''
    tz = q.get('tz', '').replace('%2B', '+').replace('%2b', '+')
    if tz and T.zone_ok(tz):
        tid = T.for_sub(row.get('sub'))
        if tid and T.set_tz(tid, tz):
            log('zone %s kept for tester %s (stick %s)' % (tz, tid, sid))
        if row.get('tz') != tz:
            def put(rs):
                if rs.get(sid):
                    rs[sid]['tz'] = tz
            PR.change(put)
    o = RL.offer(sid, row['key'], running)
    _seen(sid)
    log('update check: stick %s runs %s, %s' % (sid, running or '?', 'offered %s' % o['version'] if o else 'nothing offered'))
    _json(h, 200, {'offer': o})


def update_file(h):
    if over('file'):
        return _json(h, 429, {'error': 'Too many tries just now. Wait a minute.'})
    got = PR.signed(h, h.path.encode('utf-8'))
    if got is None:
        return
    sid, row = got
    if not _account_ok(h, sid, row):
        return
    if over_stick('file', sid, PIECES_HOUR):
        return _json(h, 429, {'error': 'Too many update pieces from this stick this hour.'})
    q = _query(h)
    sha = q.get('sha', '').lower()
    try:
        at, n = int(q.get('at', '')), int(q.get('len', ''))
    except ValueError:
        return _json(h, 400, {'error': 'Send sha, at and len.'})
    if not re.fullmatch(r'[0-9a-f]{64}', sha):
        return _json(h, 400, {'error': 'Send sha, at and len.'})
    try:
        data = RL.piece(sha, at, n)
    except ValueError:
        return _json(h, 416, {'error': 'That piece is outside the program.'})
    if data is None:
        log('update piece refused: stick %s asked for a program no longer offered' % sid)
        return _json(h, 410, {'error': 'That update is no longer offered.'})
    if at == 0:
        log('update pull started: stick %s' % sid)
    PR._bin(h, 200, data)


def pending(h):
    """No write, command delivery, receipt or change to the execution deadline."""
    if not re.fullmatch(r'/stick/pending\?n=[a-f0-9]{16}', h.path):
        return _json(h, 400, {'error': 'Invalid hint request.'})
    if over('pending'):
        return _json(h, 429, {'error': 'Try later.'})
    got = PR.signed(h, h.path.encode())
    if not got:
        return
    sid, row = got
    if not _tester(h, sid, row):
        return
    cmd = row.get('request') or {}
    ready = cmd.get('state') in DC.ACTIVE and cmd['expires'] > C.now()
    _json(h, 200, {'pending': int(ready)})


def control(h):
    try:
        size = int(h.headers.get('Content-Length', ''))
    except ValueError:
        size = -1
    if not 0 < size <= 1024:
        h.close_connection = True
        return _json(h, 400, {'error': 'Invalid report length.'})
    raw = h.rfile.read(size)
    if over('control'):
        return _json(h, 429, {'error': 'Try later.'})
    got = PR.signed(h, raw)
    if got is None:
        return
    sid, row = got
    if not _tester(h, sid, row):
        return
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if not DC.validate(data):
        return _json(h, 400, {'error': 'Invalid report.'})
    reply = DC.exchange(sid, row, data)
    if reply is None:
        return _json(h, 401, {'error': 'Pair again.'})
    if 'poll_s' in data and row.get('permissions'):
        apps = C.rows()
        if any(C.live(apps.get(k)) and apps[k].get('sub') == row['sub'] and scopes
               for k, scopes in row['permissions'].items()):
            reply['peek'] = 1
    _json(h, 200, reply)


def serve(h):
    """Answer one of ours on the page's handler h. False: not one of ours."""
    h._wb_reply = None                   # (stage C) a kept connection's handler: nothing of an earlier call's
    path = h.path.partition('?')[0]
    if path not in ROUTES:
        return False
    want = 'POST' if path in ('/stick/lift/up', '/stick/control') else 'GET'
    if h.command != want:
        C._write(h, 405, b'', {'Allow': want})
        return True
    if path == '/stick/pending':
        pending(h)
    elif path == '/stick/control':
        control(h)
    elif path == '/stick/lift/up':
        up(h)
    elif path == '/stick/update':
        update(h)
    elif path == '/stick/update/file':
        update_file(h)
    else:
        answer(h, path.rsplit('/', 1)[1])
    return True


# ---------------------------------------------------------------------------------------------- selftest
