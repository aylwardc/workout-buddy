import math
import struct
import sys

import numpy as np

sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__))))
sys.dont_write_bytecode = True
import synth as S  # noqa: E402

ALONG = 0.30      # m: the stick sits this far from the bar's middle along it (towards +X)


def rot(axis, a):
    c, s = math.cos(a), math.sin(a)
    x, y, z = axis
    return np.array([[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                     [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                     [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]])


def make(path, pieces, seed=1, sway=0.3):
    rnd = np.random.default_rng(seed)
    total = sum(p[0] for p in pieces)
    sub = 8
    fine = 1.0 / (S.RATE * sub)
    t = np.arange(int(total / fine) + 1) * fine
    keys = ('z', 'roll', 'x', 'y', 'tilt')
    tr = {k: np.zeros_like(t) for k in keys}
    cur = dict.fromkeys(keys, 0.0)
    env = np.zeros_like(t)
    t0 = 0.0
    for p in pieces:
        T = p[0]
        dv = dict(z=p[1], roll=p[2], x=p[3], y=p[4], tilt=math.radians(p[5]))
        m = (t >= t0) & (t < t0 + T)
        tau = (t[m] - t0) / T
        s = 10 * tau ** 3 - 15 * tau ** 4 + 6 * tau ** 5
        if len(p) > 6 and p[6] == 'steady':
            s = S.steady(tau)
        if len(p) > 6 and isinstance(p[6], tuple) and p[6][0] == 'dip':
            s = dip_shape(tau, p[6][1], p[6][2])[0]
        for k in keys:
            tr[k][m] = cur[k] + dv[k] * s
        if any(dv.values()):
            env[m] = np.sin(np.pi * tau) ** 2
        t0 += T
        for k in keys:
            cur[k] += dv[k]
    for k in keys:
        tr[k][t >= t0] = cur[k]
    tr['roll'] = tr['roll'] + env * 0.05 * np.sin(2 * np.pi * 0.8 * t) * sway / 0.3
    Q0 = S.rz(S.TILT[1]) @ S.ry(S.TILT[0])
    n = len(t)
    Rm = np.empty((n, 3, 3))
    pos = np.empty((n, 3))
    for i in range(n):
        # the bar: rolled about its own axis (X), then tilted about forward (Y) so that +X rises for + tilt
        Rb = rot((0, 1, 0), -tr['tilt'][i]) @ rot((1, 0, 0), tr['roll'][i])
        Rm[i] = Rb @ Q0
        centre = np.array([tr['y'][i], tr['x'][i], tr['z'][i]])
        pos[i] = centre + Rb @ np.array([ALONG, 0, 0]) + Rm[i] @ np.array([0, 0, S.RADIUS])
    accw = np.gradient(np.gradient(pos, fine, axis=0), fine, axis=0)
    idx = (np.arange(int(total * S.RATE)) * sub).astype(int)
    rows = []
    for i in idx:
        j = min(i + 1, n - 1)
        k = max(i - 1, 0)
        dR = (Rm[j] - Rm[k]) / ((j - k) * fine)
        W = Rm[i].T @ dR                           # skew: the turning in the stick's own axes
        w = np.array([W[2, 1] - W[1, 2], W[0, 2] - W[2, 0], W[1, 0] - W[0, 1]]) / 2
        f = Rm[i].T @ (accw[i] + np.array([0, 0, S.G]))
        f = f * S.ACC_SCALE + S.ACC_OFFSET
        w = w * S.GYR_SCALE + S.GYR_BIAS
        f = f + rnd.normal(0, S.ACC_NOISE, 3)
        w = w + rnd.normal(0, S.GYR_NOISE, 3)
        rows.append(np.r_[f, w])
    rows = np.array(rows)
    acc_lsb = 8 * S.G / 32768.0
    gyr_lsb = 2000 / 32768.0 * math.pi / 180
    q = np.c_[np.round(rows[:, :3] / acc_lsb), np.round(rows[:, 3:] / gyr_lsb)].clip(-32768, 32767).astype('<i2')
    nn = len(q)
    head = struct.pack('<4sHH24sIIIIHHfffHHffbbhIIIBBBB32s', b'LFT1', 1, 128, b'made up by synth_path.py', 0, nn,
                       0, 0, 200, 0, S.RATE, 200.0, nn / S.RATE, 8, 2000, acc_lsb, gyr_lsb, -1, -1, -32768, 0, 0, 0, 3, 1,
                       0xA9, 0xA9, bytes(32))
    with open(path, 'wb') as fh:
        fh.write(head)
        fh.write(q.tobytes())
    # the truth at the file's readings: the bar's middle (forward, side, up), its tilt (deg) and the stick's axis along the bar
    truth = dict(t=t[idx], fwd=tr['x'][idx], side=tr['y'][idx], up=tr['z'][idx], tilt=np.degrees(tr['tilt'][idx]),
                 axis=Q0.T @ np.array([1.0, 0, 0]), roll=np.degrees(tr['roll'][idx]))
    return truth


def dip_shape(tau, c, depth, w=0.09):


    g = np.linspace(0, 1, 4001)
    v = np.sin(np.pi * g) ** 2 * (1 - depth * np.exp(-((g - c) / w) ** 2))
    pos = np.concatenate([[0], np.cumsum((v[1:] + v[:-1]) / 2) * (g[1] - g[0])])
    tot = pos[-1]
    return np.interp(tau, g, pos / tot), np.interp(tau, g, v / tot)


def dip_truth(c, depth):
    """Where the made-up dip really is: (share of the way up, speed in lifts per second) at its slowest moment between
    the two speed peaks either side of it."""
    g = np.linspace(0.02, 0.98, 4801)
    pos, v = dip_shape(g, c, depth)
    k = int(np.argmin(np.where((g > c - 0.2) & (g < c + 0.2), v, np.inf)))
    return float(pos[k]), float(v[k])


def bench(reps=7, rom=0.42, down_s=0.9, up_s=1.3, fwd=0.08, tilt_at=None, tilt=3.0, side=0.0, pause_b=0.0, pause_t=0.0,
          dip=None, spin_at=None, spin=0.0):


    r = math.radians(39)      # the real bench sets: the bar rolled 39 degrees as it came off the hooks, and back
    p = [(3.0, 0, 0, 0, 0, 0), (0.8, 0.05, -r, 0, 0, 0), (0.8, 0, 0, 0.25, 0, 0), (0.5, 0, 0, 0, 0, 0)]
    for k in range(reps):
        tl = tilt if tilt_at == k else 0.0
        sp = math.radians(spin) if spin_at == k else 0.0
        p.append((down_s, -rom, 0, -fwd, -side, 0))
        if pause_b:
            p.append((pause_b, 0, 0, 0, 0, 0))
        p.append((up_s, rom, sp, fwd, side, tl, ('dip', dip[0], dip[1]) if dip else 'steady'))
        if tl or sp:
            p.append((0.4, 0, -sp, 0, 0, -tl))
        if pause_t:
            p.append((pause_t, 0, 0, 0, 0, 0))
    p += [(0.8, 0, 0, -0.25, 0, 0), (0.6, -0.05, r, 0, 0, 0), (3.0, 0, 0, 0, 0, 0)]
    return p


def squat(reps=6, rom=0.45, down_s=1.4, up_s=1.1, fwd=0.10, tilt=1.5):
    """Down-first squat-like reps held in the hands: the bar goes `fwd` forward on the way down and back on the way up, and
    tilts `tilt` degrees on the way down (one leg in front), level again at the top; rolled 20 degrees on each rep."""
    r = math.radians(20)
    p = [(3.0, 0, 0, 0, 0, 0)]
    for k in range(reps):
        p += [(down_s, -rom, r, fwd, 0.02, tilt), (up_s, rom, -r, -fwd, -0.02, -tilt)]
    p.append((3.0, 0, 0, 0, 0, 0))
    return p


def not_on_a_bar(reps=6, lean=55.0):
    """No bar: the stick held leaning `lean` degrees (a pocket on a thigh, a wrist), moved up and down and turned about
    its leaning axis on each rep, as a body moves it. The axis it turns about is far from level the whole set."""
    p = [(2.0, 0, 0, 0, 0, 0), (1.0, 0, 0, 0, 0, lean), (1.5, 0, 0, 0, 0, 0)]
    r = math.radians(25)
    for k in range(reps):
        p += [(0.9, 0.50, r, 0.03, 0, 0), (1.1, -0.50, -r, -0.03, 0, 0), (0.4, 0, 0, 0, 0, 0)]
    p.append((2.0, 0, 0, 0, 0, 0))
    return p


def two_sides(ups_a=(1.0,) * 5, ups_b=(1.0,) * 5, rom=0.40, down_s=1.3, gap=7.0, fwd=0.04):


    p = [(3.0, 0, 0, 0, 0, 0)]
    for k, ups in enumerate((ups_a, ups_b)):
        if k:
            p.append((gap, 0, 0, 0, 0, 0))
        for u in ups:
            p += [(down_s, -rom, 0, fwd, 0, 0), (u, rom, 0, -fwd, 0, 0, 'steady')]
    p.append((3.0, 0, 0, 0, 0, 0))
    return p


# the pieces for make() and, per lift in time order, (travel m, seconds, shape) for its truth (audit.madeup_audit's
# lift_truth gives its mean speed). Shapes: 'q' is make()'s default smooth move, 'steady' synth's steady push.
def _bounce(h=0.01, T=0.05):
    """The bar landing on the floor: a small bounce, up h and back in T seconds (sharp enough to read as an impact)."""
    return [(T / 2, h, 0, 0, 0, 0), (T / 2, -h, 0, 0, 0, 0)]


def floor_set(ups=(1.0, 1.0, 1.05, 1.1, 1.2), rom=0.58, down_s=1.0, still=0.25):
    """Every rep from the floor: the bar starts on the floor, each lift goes up `rom`, each lowering lands with a small
    bounce and lies still `still` seconds before the next lift (shorter than a set-down for a moment and than a true
    rest). Up first; put down at the end the same way."""
    p = [(3.0, 0, 0, 0, 0, 0)]
    tr = []
    for k, u in enumerate(ups):
        p.append((u, rom, 0, 0, 0, 0))
        tr.append((rom, u, 'q'))
        p.append((down_s, -rom, 0, 0, 0, 0))
        p += _bounce()
        p.append((still, 0, 0, 0, 0, 0))
    p.append((3.0, 0, 0, 0, 0, 0))
    return p, tr


def low_first(reps=5, rom=0.50, extra=0.12, up_s=0.9, down_s=1.0):
    """A first rep from the floor, `extra` m lower than the rest, which turn round in the air: picked up with a small
    bounce (the plates leaving the floor), up rom + extra, then reps of rom; set down on the floor at the end."""
    p = [(3.0, 0, 0, 0, 0, 0)] + _bounce()
    tr = []
    for k in range(reps):
        r_ = rom + extra if k == 0 else rom
        p.append((up_s, r_, 0, 0, 0, 0))
        tr.append((r_, up_s, 'q'))
        if k < reps - 1:
            p.append((down_s, -rom, 0, 0, 0, 0))
    p.append((1.2, -(rom + extra), 0, 0, 0, 0))
    p += _bounce()
    p.append((3.0, 0, 0, 0, 0, 0))
    return p, tr


def slow_start(reps=8, rom=0.28, up_s=1.4, down_s=1.2, pause=0.4):
    """A heavy, slow set that starts straight from the stillness the recording begins with: the first lift, a steady
    push, begins with no lowering before it; each lift returns, a short pause, the next lift."""
    p = [(3.0, 0, 0, 0, 0, 0)]
    tr = []
    for k in range(reps):
        p.append((up_s, rom, 0, 0, 0, 0, 'steady'))
        tr.append((rom, up_s, 'steady'))
        p.append((down_s, -rom, 0, 0, 0, 0))
        p.append((pause, 0, 0, 0, 0, 0))
    p.append((2.0, 0, 0, 0, 0, 0))
    return p, tr
