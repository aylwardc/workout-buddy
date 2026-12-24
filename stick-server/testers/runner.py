import fcntl
import json
import os
import subprocess
import sys
import threading
import time

import tester as T

P = None                    # the page's module (signin_page.py binds itself here)
HERE = os.path.dirname(os.path.abspath(__file__))
ESP32 = os.path.dirname(os.path.dirname(HERE))
TESTER_RUN = os.path.join(T.B3_BASE, 'bin', 'tester-run')
REPO_RUN = os.path.join(HERE, 'b3', 'tester-run')
SUDO = '/usr/bin/sudo'
CODE = ESP32                # same-user mode (tests): the checkout tester-run runs the jobs from

AT_ONCE = 3                 # tester jobs at once, all testers together
WAIT = 20                   # seconds a job someone waits on may wait for a turn
BG_WAIT = 900               # seconds a background job (an upload's ingest) may wait for a turn
TOKEN_MARGIN = 600          # a kept access token is used until 10 minutes before it ends
EXTRA = 30                  # seconds given beyond the job's own time limit (tester-run stops the job itself)

# from the AT_ONCE turns: at most PAGE_AT_ONCE on the whole service and PAGE_PER_TESTER for one tester; a page waits at
# most PAGE_WAIT seconds for a turn (then the front answers 503 with Retry-After). Lock files in TESTERS_DIR/page-slots/.
PAGE_AT_ONCE = 4
PAGE_PER_TESTER = 2
PAGE_WAIT = 2

_tokens = {}                # sub -> (access token, sheet id, until): memory only
_refused = {}
REFUSED_FOR = 60            # seconds a refusal is remembered (an open page asks every 4 s)
_lock = threading.Lock()
_bg = [0]                   # background jobs started and not yet ended


class Busy(Exception):
    """No turn within the wait: the service is doing AT_ONCE tester jobs already."""


def log(text):              # front.py binds its own log here
    pass


def same_user():
    return T.same_user()


# ---------------------------------------------------------------------------------------------- turns (3 at once)
def _take(wait):
    """An open lock file holding one of the AT_ONCE turns, or None when none came free within `wait` seconds."""
    d = P._path('slots')
    os.makedirs(d, mode=0o700, exist_ok=True)
    end = time.time() + wait
    while True:
        for i in range(AT_ONCE):
            fd = os.open(os.path.join(d, '%d.lock' % i), os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except OSError:
                os.close(fd)
        if time.time() >= end:
            return None
        time.sleep(0.1)


def _give(fd):
    if isinstance(fd, list):
        for f in fd:
            _give(f)
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _try(d, form, n):
    """One of n lock files named form % i in folder d, held; or None when all are held."""
    for i in range(n):
        fd = os.open(os.path.join(d, form % i), os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            os.close(fd)
    return None


def _take_page(tid, wait):


    d = P._path('page-slots')
    os.makedirs(d, mode=0o700, exist_ok=True)
    end = time.time() + wait
    mine = None
    while True:
        if mine is None:
            mine = _try(d, tid + '.%d.lock', PAGE_PER_TESTER)
        if mine is not None:
            every = _try(d, 'all.%d.lock', PAGE_AT_ONCE)
            if every is not None:
                return [mine, every]
        if time.time() >= end:
            if mine is not None:
                _give(mine)
            return None
        time.sleep(0.05)


# ---------------------------------------------------------------------------------------------- the access token
def access_token(sub):
    """(token, sheet id, until) for this account, or (None, None, None) when there is no kept sign-in or Google did
    not renew it. Kept in memory until TOKEN_MARGIN before it ends."""
    sub = str(sub or '')
    with _lock:
        t = _tokens.get(sub)
        if t and time.time() < t[2] - TOKEN_MARGIN:
            return t
        if time.time() < _refused.get(sub, 0):
            return None, None, None
    import connector as C
    acct, client = C.account(sub), P.client()
    if not acct or not client or not acct.get('refresh_token') or not acct.get('sheet'):
        return None, None, None
    st, out = P.http('POST', P.G_TOKEN, form={'client_id': client['client_id'], 'client_secret': client['client_secret'],
                                              'refresh_token': acct['refresh_token'], 'grant_type': 'refresh_token'})
    tok = out.get('access_token') if st == 200 and isinstance(out, dict) else None
    if not isinstance(tok, str) or not tok:
        log('Google did not renew a tester\'s sign-in (HTTP %d)' % st)
        with _lock:
            _refused[sub] = time.time() + REFUSED_FOR
        return None, None, None
    try:
        life = int(out.get('expires_in') or 3600)
    except (TypeError, ValueError):
        life = 3600
    t = (tok, acct['sheet'], time.time() + life)
    with _lock:
        _tokens[sub] = t
        _refused.pop(sub, None)
    return t


def forget_token(sub):
    with _lock:
        _tokens.pop(str(sub or ''), None)
        _refused.pop(str(sub or ''), None)


# ---------------------------------------------------------------------------------------------- one job
def _command(tid, wrap=()):
    """(argv, environment) that starts tester-run for this tester. wrap: tests only, a command put before it (strace)."""
    if same_user():
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'TESTER_RUN_T': T.t_dir(), 'TESTER_RUN_CODE': CODE,
               'TESTER_RUN_AS': 'wb-' + tid, 'TESTER_RUN_G_API': P.G_SHEETS,
               'TESTER_RUN_LIFT_PY': os.environ.get('LIFT_PY') or os.path.join(ESP32, 'lift', '.venv', 'bin', 'python')}
        return list(wrap) + [sys.executable, '-I', REPO_RUN], env
    return list(wrap) + [SUDO, '-n', '-u', 'wb-' + tid, TESTER_RUN], {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}


def _go(tid, job, args, stdin, env, timeout, token, sub, wrap):
    req = {'id': tid, 'job': job, 'args': [str(a) for a in args], 'timeout': int(timeout)}
    if stdin:
        req['stdin'] = stdin
    tz = T.zone_of(tid)                      # (stage C) the tester's own time zone: their dates, their "today"
    if tz and 'TZ' not in (env or {}):
        env = dict(env or {}, TZ=tz)
    if T.pages_on() and 'REPLAY_BASE' not in (env or {}):
        env = dict(env or {}, REPLAY_BASE=T.public_base())
    if env:
        req['env'] = env
    if token:
        if sub is None:
            sub = (T.read_config(tid) or {}).get('SUB')
        tok, sheet, until = access_token(sub) if sub else (None, None, None)
        if tok:
            req.update(token=tok, sheet=sheet, until=int(until))
    argv, cenv = _command(tid, wrap)
    try:
        p = subprocess.Popen(argv, env=cenv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             close_fds=True)
    except OSError as e:
        return 127, '', 'tester-run could not be started (%s)' % type(e).__name__
    try:
        out, err = p.communicate(json.dumps(req).encode('utf-8'), timeout=timeout + EXTRA)
    except subprocess.TimeoutExpired:
        try:                                 # sudo runs as root: this user may not be allowed to stop it
            p.kill()
        except OSError:
            pass
        for f in (p.stdout, p.stderr):
            try:
                f.close()
            except OSError:
                pass
        return 124, '', 'no answer from tester-run in %d s' % (timeout + EXTRA)
    return p.returncode, out.decode('utf-8', 'replace'), err.decode('utf-8', 'replace')


def run(tid, job, args=(), stdin='', env=None, timeout=60, wait=None, token=True, sub=None, wrap=(), pool=None):
    """(exit code, stdout, stderr) of `job` run as the tester's own user. Busy when no turn came within `wait` s
    (default WAIT, read at each call). pool='page': a turn from the page jobs' own pool (default wait PAGE_WAIT)."""
    wait = (PAGE_WAIT if pool == 'page' else WAIT) if wait is None else wait
    if not isinstance(tid, str) or not T.ID_OK.fullmatch(tid):
        return 3, '', 'not a tester id of six lowercase letters'
    turn = _take_page(tid, wait) if pool == 'page' else _take(wait)
    if turn is None:
        log('busy: %s for tester %s waited %d s for a turn' % (job, tid, wait))
        raise Busy()
    try:
        return _go(tid, job, list(args), stdin, env, timeout, token, sub, wrap)
    finally:
        _give(turn)


def spawn(tid, job, args=(), timeout=600, token=True, sub=None):
    """`job` in the background (never waited for); it waits up to BG_WAIT for a turn."""
    def go():
        try:
            rc, _out, err = run(tid, job, args, timeout=timeout, wait=BG_WAIT, token=token, sub=sub)
            if rc:
                log('%s for tester %s ended with exit %d (%s)' % (job, tid, rc, _last(err)))
        except Busy:
            log('%s for tester %s not run: no turn in %d s' % (job, tid, BG_WAIT))
        except Exception as e:      # a background job never fails its caller
            log('%s for tester %s failed (%s)' % (job, tid, type(e).__name__))
        finally:
            with _lock:
                _bg[0] -= 1
    with _lock:
        _bg[0] += 1
    threading.Thread(target=go, daemon=True).start()


def _last(text):
    lines = [x for x in (text or '').strip().splitlines() if x.strip()]
    return lines[-1][:120] if lines else ''


def idle(limit=300):
    """Waits until no background job started here is running (tests)."""
    t0 = time.time()
    while time.time() - t0 < limit:
        with _lock:
            if _bg[0] <= 0:
                return True
        time.sleep(0.2)
    return False
