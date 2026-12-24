import json
import os
import sys

from . import data as D

LEAK_S = 4.0
KEEP = 2          # every 2nd point of the learner's 25 a second


def line(path):
    import contextlib
    import io
    import learn
    with contextlib.redirect_stdout(io.StringIO()):
        h, rate, acc, gyr, r = learn.read_and_analyze(path)
    P = learn.physics_of(r, acc)
    z = learn.leaky_sum(P['s'], 1.0 / P['fs'], LEAK_S)
    return dict(fs=round(P['fs'] / KEEP, 4), leak_s=LEAK_S, cm=[round(100 * float(x), 1) for x in z[::KEEP]])


def write(path, out_dir):
    rec = os.path.splitext(os.path.basename(path))[0]
    try:
        o = line(path)
    except (Exception, SystemExit):  # noqa: BLE001 (a look beside the page: never a reason for the page to fail)
        return False
    out = os.path.join(out_dir, rec + '.simple.json')
    tmp = out + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            json.dump(o, f, separators=(',', ':'))
        os.chmod(tmp, 0o600)
        os.replace(tmp, out)
    finally:
        os.umask(old)
    return True


if __name__ == '__main__':
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    for p in sys.argv[2:]:
        print(os.path.basename(p), 'ok' if write(p, sys.argv[1]) else 'not made')
