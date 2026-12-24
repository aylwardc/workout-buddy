"""One-use invitations. Only wb crosses the privilege boundary, between reserve and publish
and after cancellation. The account lock covers all decisions and writes, including legacy
links. Ordinary page requests don't need it. A claim survives an interrupted callback.
"""
import grp
import json
import os
import pwd
import secrets
import stat
import sys
import tempfile
import time

import tester as T


class Unavailable(Exception):
    pass


class Closed(Exception):
    pass


def rows():
    # Never interpret an unreadable ledger as permission to start over.
    try:
        with open(T.P._path('invites.json')) as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(r, dict) for r in data.values()):
        raise Unavailable
    return data


def save(data):
    T.P.keep(T.P._path('invites.json'), data)


def valid(r):
    # Older servers only understand 'until'. They must not accept a reservation as a legacy link.
    end = r.get('expires' if 'tid' in r else 'until')
    return not r.get('used') and isinstance(end, (int, float)) and time.time() < end


def lookup(code):
    try:
        r = rows().get(code, {})
        return r if valid(r) else None
    except (OSError, ValueError, Unavailable):
        return None


def pending(data, sub):
    return any(r.get('sub') == sub and valid(r) for r in data.values())


def worker_id(tid):
    st = os.lstat(T._t(tid))
    if not stat.S_ISDIR(st.st_mode):
        raise Unavailable
    return [st.st_uid, st.st_dev, st.st_ino]


def check_worker(r):
    """Recheck the very directory prepared by fresh. Probe tester-run without any credentials."""
    tid = r['tid']
    if (not isinstance(tid, str) or not T.ID_OK.fullmatch(tid) or not T.pages_on()
            or worker_id(tid) != r.get('worker')):
        raise Unavailable
    if not T.same_user():
        try:
            u = pwd.getpwnam('wb-' + tid)
            g = grp.getgrnam('wbtesters')
            service = grp.getgrnam('wbsvc')
            primary = grp.getgrgid(u.pw_gid)
        except KeyError:
            raise Unavailable
        if (u.pw_dir != T._t(tid) or u.pw_shell != '/usr/sbin/nologin' or not 0 < u.pw_uid < 1000
                or primary.gr_name != u.pw_name or u.pw_name not in g.gr_mem
                or set(os.getgrouplist(u.pw_name, u.pw_gid)) != {u.pw_gid, g.gr_gid}
                or service.gr_gid in (g.gr_gid, u.pw_gid)):
            raise Unavailable
    for part in ('', 'lift', 'state', 'replays', 'profiles', 'cache', 'cache/learn', 'coach', 'door', 'tmp',
                 'config', 'labels.json'):
        st = os.lstat(T._t(tid, part) if part else T._t(tid))
        file = part in ('config', 'labels.json')
        if not (stat.S_ISREG if file else stat.S_ISDIR)(st.st_mode):
            raise Unavailable
        if not T.same_user():
            modes = (0o660,) if file else ((0o2770, 0o700) if part == 'replays' else (0o2770,))
            if st.st_uid != u.pw_uid or st.st_gid != service.gr_gid or stat.S_IMODE(st.st_mode) not in modes:
                raise Unavailable
    try:
        rc, _, _ = T.P.R.run(tid, 'coach-tools', token=False, timeout=15)
    except T.P.R.Busy:
        raise Unavailable
    if rc:
        raise Unavailable


def reserve(data):
    if not T.pages_on() or not T.P.client():
        raise SystemExit('configure Google and enable pages before inviting')
    tid = T.fresh_id(r.get('tid') for r in data.values())
    data[secrets.token_urlsafe(24)] = dict(tid=tid, made=time.strftime('%Y-%m-%d %H:%M'))
    save(data)
    print(tid)


def status(r):
    if r.get('retired'):
        return 'retired'
    if r.get('cancelled'):
        return 'cleanup pending'
    if not r.get('worker'):
        return 'preparation incomplete (inspect manually)'
    if not r.get('expires'):
        return 'unpublished'
    if r.get('used') == 'forgotten':
        return 'revoked by forget'
    if r.get('used'):
        if r.get('target') != r['tid']:
            return 'spare (account already active)'
        return 'activated' if os.path.lexists(T._conf(r['tid'])) else 'removed'
    state = 'open' if valid(r) else 'expired'
    return state + (' (interrupted, subject locked)' if r.get('sub') else '')


@T.account_lock()
def command(cmd, tid=None):
    data = rows()
    if cmd == 'reserve':
        return reserve(data)
    if cmd == 'list':
        for r in data.values():
            if 'tid' in r:
                print(r['tid'], r['made'], status(r))
        return
    if not tid or not T.ID_OK.fullmatch(tid):
        raise Unavailable
    if cmd == 'check-remove':
        if not os.path.isfile(T._conf(tid)):
            raise SystemExit('no active worker record; use wb cancel-invite ID for an unused reservation')
        # Block reauthorization during and after an interrupted wb remove.
        os.close(os.open(T._conf(tid + '.removing'), os.O_WRONLY | os.O_CREAT, 0o600))
        for r in data.values():
            if r.get('target') == tid and not r.get('used'):
                r['used'] = 'removed'
        save(data)
        return
    matches = [(k, r) for k, r in data.items() if r.get('tid') == tid]
    if len(matches) != 1 or os.path.lexists(T._conf(tid)):
        raise Unavailable
    code, r = matches[0]
    if cmd == 'publish' and 'worker' not in r:
        r['worker'] = worker_id(tid)
        save(data)
        check_worker(r)
        r['expires'] = time.time() + 7 * 86400
        save(data)
        print('%s/?invite=%s   (one sign-in, good for 7 days)' % (T.P.PUBLIC, code))
    elif cmd == 'cancel' and r.get('worker') and not r.get('retired'):
        if r.get('used') and r['used'] not in ('cancelled', 'forgotten') and r.get('target') == tid:
            raise Unavailable
        if not r.get('cancelled') or os.path.lexists(T._t(tid)):
            if worker_id(tid) != r['worker']:
                raise Unavailable
        r.update(used='cancelled', cancelled=True)
        save(data)
    elif cmd == 'retired' and r.get('cancelled'):
        r['retired'] = True
        save(data)
    else:
        raise Unavailable


def existing(sub):
    # A best-effort listing can miss a damaged or unreadable record. Never assign a
    # second worker in that case, or choose between conflicting mappings.
    active = None
    for tid in os.listdir(T._conf()):
        if not T.ID_ANY.fullmatch(tid):
            continue
        record = T._parse(T._conf(tid))
        if not T.P.C.valid_sub(record.get('SUB')):
            raise Unavailable
        if record['SUB'] == sub:
            if active or record.get('ACCOUNT') != T.account_path(sub):
                raise Unavailable
            active = tid
    return active


def bind(tid, sub):
    """Publish a complete record atomically without replacing any existing mapping."""
    with tempfile.NamedTemporaryFile(mode='w', dir=T._conf()) as f:
        f.write(T.record_for(sub))
        f.flush()
        os.link(f.name, T._conf(tid))


@T.account_lock()
def activate(code, who, tokens, reserved):
    p = T.P
    data = rows()
    r = data.get(code, {})
    sub = who['sub']
    if not valid(r) or reserved != ('tid' in r) or not p.C.valid_sub(sub):
        raise Closed
    if r.get('sub', sub) != sub or ('sub' not in r and pending(data, sub)):
        raise Closed

    path = T.account_path(sub)
    old = p.C.account(sub)
    if os.path.lexists(path) and (not old or not old.get('sheet')):
        raise Unavailable
    active = existing(sub) if reserved else T.for_sub(sub)
    if active and os.path.lexists(T._conf(active + '.removing')):
        raise Unavailable
    if reserved:
        tid = r['tid']
        if not isinstance(tid, str) or not T.ID_OK.fullmatch(tid):
            raise Unavailable
        if os.path.lexists(T._conf(tid)) and not (active == tid == r.get('target')):
            raise Unavailable
        if active and active != tid:
            if not old or not stat.S_ISDIR(os.lstat(T._t(active)).st_mode):
                raise Unavailable
        target = active or tid
        if r.get('target', target) != target:
            raise Unavailable
        r['target'] = target
    # Persist the winner before any remote side effect. Only that exact subject can retry.
    r['sub'] = sub
    save(data)
    if reserved:
        check_worker(r)

    def remember(sid):
        r['sheet'] = sid
        save(data)

    sid = old['sheet'] if old else p.make_sheet(tokens['access_token'], r.get('sheet'), remember)
    if not sid:
        raise Unavailable
    if reserved and (not T.pages_on() or worker_id(tid) != r['worker']):
        raise Unavailable
    if not valid(r):
        raise Closed
    stamp = time.strftime('%Y-%m-%d %H:%M')
    account = dict(old or {}, sub=sub, email=who.get('email', ''), refresh_token=tokens['refresh_token'],
                   sheet=sid, last=stamp, invite=code)
    account.setdefault('first', stamp)
    account.setdefault('sessions_from', time.time())
    # A new sign-in must never be visible without its record. If interrupted between
    # the two writes, the recorded target above allows only the same subject to resume.
    if reserved and not active:
        bind(tid, sub)
    try:
        p.keep(path, account)
    except OSError:
        if reserved and not active:
            os.unlink(T._conf(tid))
        raise
    cookie = p.PG.session_cookie(sub) if reserved else None
    r['used'] = stamp
    r.pop('sheet', None)
    save(data)
    p.R.forget_token(sub)
    return sid, cookie


if __name__ == '__main__':
    import signin_page
    try:
        command(*sys.argv[1:])
    except (Unavailable, OSError, ValueError):
        raise SystemExit('invitation operation refused; inspect wb invites and tester-admin check')
