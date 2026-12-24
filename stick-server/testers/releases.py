#!/usr/bin/env python3


import hashlib
import hmac
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
P = None                    # the page's module (signin_page.py binds itself here; the command line imports it)

MARK = re.compile(rb'WBTESTER:([0-9]{8}-[0-9]{4}):(release|debug);')
VERSION = re.compile(r'[0-9]{8}-[0-9]{4}')
SLOT = 3145728              # stick/partitions.csv: a program slot (3 MB)
SIZE_MIN = 65536
PIECE_MAX = 32768           # stick/tester_rules.h PIECE_MAX
_cache = {}                 # path -> (mtime, bytes): the offered program read once


def _dir(*p):
    return P._path('releases', *p)


def _ready():
    P._ready()
    os.makedirs(_dir(), mode=0o700, exist_ok=True)
    os.chmod(_dir(), 0o700)


def _write(path, data, mode=0o600):
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), mode)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def check(data, debug_ok=False):
    """(version, flavour) of a testers' program, or raises ValueError with the reason in plain words."""
    if len(data) < SIZE_MIN or len(data) > SLOT:
        raise ValueError('not a stick program: %d bytes (a program is %d to %d)' % (len(data), SIZE_MIN, SLOT))
    if data[0] != 0xE9:
        raise ValueError('not a stick program (an ESP32 program starts with the byte E9)')
    marks = MARK.findall(data)
    if data.count(b'WBTESTER:') != 1 or len(marks) != 1:
        raise ValueError('expected exactly one firmware release marker, found %d'
                         % data.count(b'WBTESTER:'))
    version, flavour = marks[0][0].decode(), marks[0][1].decode()
    if flavour == 'debug' and not debug_ok:
        raise ValueError('the debug flavour (with the local test page) is offered only with --debug-ok')
    return version, flavour


def add(data, debug_ok=False):
    """Keeps the program and offers it. Returns its record."""
    version, flavour = check(data, debug_ok)
    sha = hashlib.sha256(data).hexdigest()
    _ready()
    rec_path = _dir(version + '.json')
    old = P.load(rec_path, None)
    if isinstance(old, dict) and old.get('sha256') != sha:
        raise ValueError('version %s is kept already with other contents: build again (a new version)' % version)
    if not isinstance(old, dict):
        _write(_dir(version + '.bin'), data)
        old = {'version': version, 'flavour': flavour, 'size': len(data), 'sha256': sha,
               'added': time.strftime('%Y-%m-%d %H:%M')}
        P.keep(rec_path, old)
    P.keep(_dir('offered.json'), {'version': version, 'since': time.strftime('%Y-%m-%d %H:%M')})
    return old


def offered():
    """The record of the release offered, or None."""
    o = P.load(_dir('offered.json'), None)
    v = o.get('version') if isinstance(o, dict) else None
    if not isinstance(v, str) or not VERSION.fullmatch(v):
        return None
    r = P.load(_dir(v + '.json'), None)
    if not isinstance(r, dict) or r.get('version') != v or not os.path.isfile(_dir(v + '.bin')):
        return None
    return r


def off():
    try:
        os.remove(_dir('offered.json'))
        return True
    except FileNotFoundError:
        return False


def offer_sig(key_hex, stick_id, version, size, sha):
    msg = 'wb-offer\n%s\n%s\n%d\n%s' % (stick_id, version, size, sha)
    return hmac.new(bytes.fromhex(key_hex), msg.encode(), hashlib.sha256).hexdigest()


def offer(stick_id, key_hex, running):
    r = offered()
    if not r or r['version'] == running:
        return None
    return {'version': r['version'], 'size': r['size'], 'sha256': r['sha256'],
            'sig': offer_sig(key_hex, stick_id, r['version'], r['size'], r['sha256'])}


def _bytes(r):
    p = _dir(r['version'] + '.bin')
    m = os.stat(p).st_mtime
    c = _cache.get(p)
    if not c or c[0] != m:
        data = open(p, 'rb').read()
        if hashlib.sha256(data).hexdigest() != r['sha256']:
            raise ValueError('the kept file of %s does not match its record' % r['version'])
        _cache.clear()
        _cache[p] = c = (m, data)
    return c[1]


def piece(sha, at, n):
    """The bytes asked for, or None (not the release offered). Raises ValueError for a range outside it."""
    r = offered()
    if not r or not isinstance(sha, str) or not hmac.compare_digest(sha, r['sha256']):
        return None
    if not (isinstance(at, int) and isinstance(n, int) and 0 <= at < r['size'] and 0 < n <= PIECE_MAX and
            at + n <= r['size']):
        raise ValueError('outside the program')
    return _bytes(r)[at:at + n]


def cmd_list():
    o = offered()
    rows = []
    try:
        names = sorted(f for f in os.listdir(_dir()) if f.endswith('.json') and VERSION.fullmatch(f[:-5]))
    except OSError:
        names = []
    for f in names:
        r = P.load(_dir(f), {}) or {}
        rows.append('%s  %-7s %8d bytes  sha256 %s...  added %s%s' % (
            r.get('version'), r.get('flavour'), r.get('size', 0), str(r.get('sha256', ''))[:16], r.get('added', '?'),
            '  OFFERED' if o and o['version'] == r.get('version') else ''))
    print('\n'.join(rows) or 'no releases kept')
    if rows and not o:
        print('nothing is offered (releases.py off); `add` a kept file to offer it again')


def main(argv):
    global P
    if P is None:
        import signin_page
        P = signin_page
    cmd = argv[0] if argv else ''
    if cmd == 'add' and len(argv) >= 2 and argv[1] == '-' and set(argv[2:]) <= {'--debug-ok'}:
        data = sys.stdin.buffer.read(SLOT + 1)
        try:
            r = add(data, '--debug-ok' in argv[2:])
        except ValueError as e:
            print('refused: %s' % e)
            return 1
        print('offered: version %s (%s), %d bytes, sha256 %s' % (r['version'], r['flavour'], r['size'], r['sha256']))
        return 0
    if cmd == 'list' and len(argv) == 1:
        cmd_list()
        return 0
    if cmd == 'off' and len(argv) == 1:
        print('nothing is offered now' if off() else 'nothing was offered')
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
