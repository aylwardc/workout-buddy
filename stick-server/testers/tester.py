#!/usr/bin/env python3
'Account records. Use wb for account creation and removal.'


import contextlib
import fcntl
import os
import re
import secrets
import shutil
import stat
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
P = None                    # the page's module (signin_page.py binds itself here; the command line imports it)

ID_ALPHABET = 'abcdefghjkmnpqrstvwxyz'     # (B3) letters only: the id is part of a Unix user's name, wb-<id>
ID_LEN = 6
ID_OK = re.compile(r'[a-z]{6}')              # (B3) what tester-run and tester-admin accept
ID_ANY = re.compile(r'[a-z0-9]{6}')          # an id made before B3 could hold digits (same-user mode still reads it)
SHEET_PY = os.path.join(os.path.dirname(HERE), 'sheet.py')
B3_BASE = os.environ['TESTERS_BASE']
B3_T = os.path.join(B3_BASE, 't')


def same_user():
    """(B3) True only when the tests set TESTERS_SAME_USER=1: no sudo, every job as this user (B1 and B2's way)."""
    return os.environ.get('TESTERS_SAME_USER') == '1'


def t_dir():
    if same_user():
        return os.environ.get('TESTERS_T_DIR') or P._path('t')
    return B3_T


def _t(*p):
    return os.path.join(t_dir(), *p)


def _conf(*p):
    """(B3) the service's own record of each tester: TESTERS_DIR/t-conf/, where no tester's user can write."""
    return P._path('t-conf', *p)


@contextlib.contextmanager
def account_lock():
    """One writer across HTTP threads and CLI processes. Lock a stable inode, never replaced JSON."""
    P._ready()
    fd = os.open(P._path('accounts.lock'), os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _parse(path):
    out = {}
    with open(path) as f:
        for line in f:
            k, _, v = line.strip().partition('=')
            if k and not k.startswith('#'):
                out[k] = v
    return out


def read_config(tid):
    """The service's record of tester `tid` ({"SUB", "ACCOUNT", "MADE"}), or None. Read from TESTERS_DIR/t-conf/<id>.
    A folder made before B3 has only its own `config`: that is read only when the folder and the file are this user's
    own (same-user mode, or before migrate.sh), never a file a tester's user could have written."""
    if not isinstance(tid, str) or not ID_ANY.fullmatch(tid):
        return None
    try:
        return _parse(_conf(tid))
    except OSError:
        pass
    try:
        me = os.getuid()
        d, f = os.lstat(_t(tid)), os.lstat(_t(tid, 'config'))
        if stat.S_ISDIR(d.st_mode) and stat.S_ISREG(f.st_mode) and d.st_uid == me and f.st_uid == me:
            return _parse(_t(tid, 'config'))
    except OSError:
        pass
    return None


def _ids():
    ids = set()
    for d in (_conf(), _t()):
        try:
            ids |= {n for n in os.listdir(d) if ID_ANY.fullmatch(n)}
        except OSError:
            pass
    return sorted(ids)


def testers():
    """[(id, record)] of every tester."""
    out = []
    for tid in _ids():
        c = read_config(tid)
        if c and c.get('SUB'):
            out.append((tid, c))
    return out


def for_sub(sub):
    """The tester id of this Google account, or None."""
    return next((tid for tid, c in testers() if c.get('SUB') == str(sub)), None)


def account_path(sub):
    return P._path('accounts', '%s.json' % sub)


# ---------------------------------------------------------------------------------------------- the tester's time zone

# with each update check; it is kept as TZ= in the service's record (t-conf/<id>), the first time and whenever it
# changes, and every job of that tester runs with it (runner.py gives it, bin/tester-run checks it again), so the

ZONEINFO = '/usr/share/zoneinfo'
ZONE_FORM = re.compile(r'[A-Za-z0-9_+-]{1,32}(/[A-Za-z0-9_+-]{1,32}){0,2}')


def zone_ok(tz):
    """True when `tz` names a zone of this computer's time zone database ("America/New_York", "UTC")."""
    if not isinstance(tz, str) or len(tz) > 64 or not ZONE_FORM.fullmatch(tz):
        return False
    if tz.split('/', 1)[0] in ('posix', 'right') or tz in ('localtime', 'posixrules', 'Factory'):
        return False
    f = os.path.realpath(os.path.join(ZONEINFO, tz))
    if not f.startswith(ZONEINFO + os.sep) or not os.path.isfile(f):
        return False
    try:
        with open(f, 'rb') as h:
            return h.read(4) == b'TZif'
    except OSError:
        return False


@account_lock()
def set_tz(tid, tz):
    """Keeps `tz` as the tester's zone (the service's record only). True when it changed; False when it was the same,
    the zone is not one, or there is no such tester."""
    if not zone_ok(tz) or not isinstance(tid, str) or not ID_ANY.fullmatch(tid):
        return False
    p = _conf(tid)
    try:
        with open(p) as f:
            lines = f.read().splitlines()
    except OSError:
        return False
    if any(x == 'TZ=' + tz for x in lines):
        return False
    lines = [x for x in lines if not x.startswith('TZ=')] + ['TZ=' + tz]
    tmp = p + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write('\n'.join(lines) + '\n')
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return True


def zone_of(tid):
    """The tester's kept zone, or None."""
    tz = (read_config(tid) or {}).get('TZ')
    return tz if zone_ok(tz) else None


# name behind "Sign in with Google" (pages.py). Off until the file pages-on is made in the service's folder.
def pages_on():
    return os.path.isfile(P._path('pages-on'))


def public_base():
    """The service's public origin (signin_page.PUBLIC, the unit's TESTERS_PUBLIC): a tester's Replay links start
    with it, followed by /replay/<recording>.html."""
    return P.PUBLIC.rstrip('/')


def env_for(tid, base=None):
    """The environment sheet.py runs in for this tester: `base` (default this process's) with every per-person path
    in the tester's folder, the switches of a tester, and the tester's kept sign-in by its path. None: no such tester.
    (B3: the service no longer starts jobs with it: bin/tester-run builds the same per-person settings from nothing,
    with an access token in place of the kept sign-in. It stays for `env`, sheet.py by hand, and the tests.)"""
    c = read_config(tid)
    if not c or not c.get('SUB'):
        return None
    d = _t(tid)
    env = dict(os.environ if base is None else base)
    for k in [k for k in env if (k.startswith(('SHEET_', 'LIFT_', 'REPLAY_', 'TODAY_', 'NOTES_', 'COACH_', 'DOOR_')) or
              k == 'NETLOOP_STATUS') and k != 'LIFT_PY']:
        del env[k]
        # (LIFT_PY, B3: which Python runs the lift code, a program and not a person's path, is kept: a worktree's tests)
    env.update({
        'LIFT_DIR': os.path.join(d, 'lift'),
        'LIFT_RECORDINGS': os.path.join(d, 'lift'),
        'SHEET_STATE': os.path.join(d, 'state'),
        'SHEET_CONFIG': os.path.join(d, 'config'),
        'TODAY_DIR': os.path.join(d, 'state', 'today'),
        'LIFT_LABELS': os.path.join(d, 'labels.json'),
        'LIFT_PROFILES': os.path.join(d, 'profiles'),
        'LIFT_REPLAYS': os.path.join(d, 'replays'),
        'LIFT_LEARN_CACHE': os.path.join(d, 'cache', 'learn'),
        'NETLOOP_STATUS': os.path.join(d, 'netloop-status.json'),
        'REPLAY_CONF': os.path.join(d, 'replay.conf'),
        'REPLAY_BASE': public_base() if pages_on() else '',
        'SHEET_NO_LEARNER': '1',
        'SHEET_NO_CAL': '1',
        'SHEET_BG_ONE': '1',
        'SHEET_GOOGLE': c.get('ACCOUNT') or account_path(c['SUB']),
        'SHEET_GOOGLE_CLIENT': P._path('google-web-client'),
        'SHEET_GOOGLE_API': P.G_SHEETS,
        'SHEET_GOOGLE_TOKEN': P.G_TOKEN,
        'TESTERS_DIR': P.DIR,

        # address and no sign-in of its own: the testers' connector signs people in), the door's folder (a tester's

        'COACH_DIR': os.path.join(d, 'coach'),
        'COACH_CONFIG': os.path.join(d, 'coach-config'),
        'DOOR_DIR': os.path.join(d, 'door'),
    })
    env.pop('TZ', None)
    if zone_ok(c.get('TZ')):
        env['TZ'] = c['TZ']
    return env


def _account(part):
    hit = [a for a in P.accounts() if part and part.lower() in a.get('email', '').lower()]
    if len(hit) != 1:
        raise SystemExit('%d signed-in people match: name one' % len(hit))
    return hit[0]


def _write_new(path, text, mode):
    """A new file (never one already there, never through a link), with this mode."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), mode)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    os.chmod(path, mode)


def fresh_id(reserved):
    os.makedirs(_conf(), mode=0o700, exist_ok=True)
    os.chmod(_conf(), 0o700)
    taken = set(reserved) | {n.split('.')[0] for n in os.listdir(_conf())}
    while True:
        tid = ''.join(secrets.choice(ID_ALPHABET) for _ in range(ID_LEN))
        if tid not in taken and not os.path.lexists(_t(tid)):
            return tid


def record_for(sub):
    made = time.strftime('%Y-%m-%d %H:%M')
    return ("# a tester of the testers' service (testers/tester.py); no secret is kept here\n"
            "SUB=%s\nACCOUNT=%s\nMADE=%s\n" % (sub, account_path(sub), made))


@account_lock()
def new(part):
    a = _account(part)
    old = for_sub(a['sub'])
    if old:
        print('%s has a folder already: %s' % (P.masked(a.get('email')), old))
        return old
    import invitations as I
    rows = I.rows()
    if I.pending(rows, a['sub']):
        raise SystemExit('invitation in progress: retry that invitation')
    tid = fresh_id(r.get('tid') for r in rows.values())
    record = record_for(a['sub'])
    d = _t(tid)
    if same_user():
        os.makedirs(_t(), mode=0o700, exist_ok=True)
        os.makedirs(d, mode=0o700)
        for sub in ('lift', 'state', 'replays', 'profiles', os.path.join('cache', 'learn')):
            os.makedirs(os.path.join(d, sub), mode=0o700)
        _write_new(os.path.join(d, 'labels.json'), '{}\n', 0o600)
        _write_new(os.path.join(d, 'config'), record, 0o600)
    _write_new(_conf(tid), record, 0o600)
    if same_user():
        print('%s: folder made, id %s' % (P.masked(a.get('email')), tid))
    else:
        # (B3) the user and the folder are root's to make: `wb new` runs tester-admin add next and reads this line
        print('%s: record made, id %s' % (P.masked(a.get('email')), tid))
        print('next, as a person with sudo: sudo %s/bin/tester-admin add %s' % (B3_BASE, tid))
    return tid


def cmd_list():
    acc = {a['sub']: a for a in P.accounts()}
    rows = testers()
    for tid, c in rows:
        a = acc.get(c['SUB'])
        lift = os.path.join(_t(tid), 'lift')
        try:
            n = len([f for f in os.listdir(lift) if f.endswith('.bin')])
        except OSError:
            n = 0
        print('%s  %-28s made %s, %d recording%s%s' % (tid, P.masked(a.get('email')) if a else '(signed out)',
                                                      c.get('MADE', '?'), n, '' if n == 1 else 's',
                                                      '' if a else ': no kept sign-in, sets wait'))
    print('%d tester%s' % (len(rows), '' if len(rows) == 1 else 's'))


def cmd_env(tid):
    env = env_for(tid, base={})
    if env is None:
        raise SystemExit('no tester %s' % tid)
    for k in sorted(env):
        print('%s=%s' % (k, env[k]))


@account_lock()
def remove(tid):
    if not read_config(tid):
        raise SystemExit('no tester %s' % tid)
    when = time.strftime('%Y%m%d-%H%M%S')
    if same_user():
        dest = P._path('t-removed', '%s-%s' % (tid, when))
        os.makedirs(os.path.dirname(dest), mode=0o700, exist_ok=True)
        shutil.move(_t(tid), dest)
    else:
        # (B3) the folder and the user are root's: `tester-admin remove ID` (wb remove runs it first, then this)
        dest = B3_BASE + '/removed/ by tester-admin remove (root only); the record kept aside'
    if os.path.exists(_conf(tid)):      # the record is kept beside, no longer a tester
        os.replace(_conf(tid), _conf('%s.removed-%s' % (tid, when)))
    print('%s moved aside to %s (nothing deleted)' % (tid, dest))


def main(argv):
    global P
    if P is None:
        import signin_page
        P = signin_page
    cmd = argv[0] if argv else ''
    if cmd == 'new' and len(argv) > 1:
        new(argv[1])
    elif cmd == 'list':
        cmd_list()
    elif cmd == 'env' and len(argv) > 1:
        cmd_env(argv[1])
    elif cmd == 'remove' and len(argv) > 1:
        remove(argv[1])
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
