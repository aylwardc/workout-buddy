#!/usr/bin/env python3


import math
import os
import struct
import sys

import numpy as np

HEADER = struct.Struct('<4sHH24sIIIIHHfffHHffbbhIIIBBBB32s')
FIELDS = ('magic version header_bytes build start_epoch samples lost patched nominal_hz reps measured_hz sensor_hz '
          'seconds acc_range_g gyr_range_dps acc_to_ms2 gyr_to_rads batt_start batt_stop temp_c100 marks '
          'worst_gap_us fit_resid_us stop_reason flags acc_conf gyr_conf reserved').split()

# The rules. Each value is a property of how a bar or the stick moves, not fitted to the two recordings;
# test_real.py --sensitivity shows how much the results move when each is changed by a third.
RULES = dict(
    JERK=3.0,          # m/s^2 between two readings (600 m/s^3): smooth lifting changes by under 1, a knock by 6 to 30
    KNOCK_GROUP=0.15,  # s: the bounces of one set-down come within this of each other
    WINDOW=0.25,       # s: averaging window for rests; one to two periods of the magnet wobble (4 to 6 a second)
    ACC_TOL=0.30,      # m/s^2: averaged acceleration this close to gravity looks still (3 % of g)
    GYRO_TOL=0.20,     # rad/s averaged: 11 deg/s; a bar carried in the hands turns more than this
    GYRO_WOBBLE=1.0,   # rad/s averaged, allowed just after a knock: a wobble of 3 to 10 rad/s does not average out in one window
    RING=1.5,          # s after a knock in which a wobble is allowed: the ringing dies in about a second
    MIN_REST=0.20,     # s: the shortest pause counted (touch-and-go bottoms pause 0.2 to 0.3 s)
    SPEED_GATE=0.35,   # m/s: a short quiet stretch is a rest only if the running speed agrees (a third of a slow lift)
    SURE_REST=0.60,    # s: quiet this long is a rest whatever the running speed says (no lift is that steady that long)
    HOVER=0.50,        # s: a quiet stretch followed this soon by a knock and a rest was a slow set-down
    TAU=0.30,          # s: how fast "up" is pulled toward gravity in a rest; longer than the wobble's period
    CAL_GYRO=0.15,     # rad/s: readings turning less than this are used to measure gravity in the calibration rest
    REP_MIN_M=0.10,    # m: a move shorter than this is not half a rep
    REP_REL=0.40,      # a move must also be this share of the largest
)
DEFAULT_BIAS = np.zeros(3)
IN = 0.0254


# ------------------------------------------------------------------ reading
def read_bin(path):
    with open(path, 'rb') as stream:
        data = stream.read()
    if data[:4] != b'LFT1':
        raise SystemExit('%s is not a Lift recording.' % path)
    h = dict(zip(FIELDS, HEADER.unpack_from(data, 0)))
    o, n = h['header_bytes'], h['samples']
    raw = np.frombuffer(data, dtype='<i2', count=n * 6, offset=o).reshape(n, 6).astype(float)
    acc = raw[:, :3] * h['acc_to_ms2']
    gyr = raw[:, 3:] * h['gyr_to_rads']
    rate = h['measured_hz'] or h['nominal_hz']

    # files and for recordings made before any calibration). The readings above stay as read; analyze.py applies it.
    import liftcal
    h['cal'] = liftcal.unpack(h['reserved'])
    return h, rate, acc, gyr


# ------------------------------------------------------------------ helpers
def smooth(x, k):
    c = np.ones(k) / k
    if x.ndim == 1:
        return np.convolve(x, c, 'same')
    return np.stack([np.convolve(x[:, i], c, 'same') for i in range(x.shape[1])], 1)


def spans(mask):
    """[(start, end)] of the True runs (end exclusive)."""
    d = np.diff(np.r_[0, np.asarray(mask).astype(int), 0])
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def long_runs(ok, m):
    out = np.zeros(len(ok), bool)
    for s, e in spans(ok):
        if e - s >= m:
            out[s:e] = True
    return out


def turn(u, w, dt):
    """A direction fixed in the room, in the stick's axes, after the stick turns by w (rad/s) for dt."""
    wn = math.sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2])
    th = wn * dt
    if th < 1e-12:
        return u
    k = w / wn
    c, s = math.cos(th), -math.sin(th)
    return u * c + np.cross(k, u) * s + k * (k @ u) * (1 - c)


# ------------------------------------------------------------------ the steps
def gyro_bias(gyr, dt, known=None, known_from='neutral fallback'):


    known = DEFAULT_BIAS if known is None else np.asarray(known, float)
    quiet = long_runs(np.linalg.norm(gyr - known, axis=1) < 0.03, int(1.0 / dt))
    if quiet.sum() >= int(1.0 / dt):
        return gyr[quiet].mean(0), 'measured in %.1f s dead still in this recording' % (quiet.sum() * dt)
    return known.copy(), '%s (no dead-still second in this recording)' % known_from


def find_knocks(am, dt, R):
    jerk = np.r_[0, np.abs(np.diff(am))]
    idx = np.flatnonzero(jerk > R['JERK'])
    knock = np.zeros(len(am), bool)
    groups = []
    for i in idx:
        if groups and (i - groups[-1][1]) * dt <= R['KNOCK_GROUP']:
            groups[-1][1] = i
        else:
            groups.append([i, i])
    for s, e in groups:
        knock[max(0, s - 1):e + 1] = True
    return jerk, knock, [(max(0, s - 1), e + 1) for s, e in groups]


def find_rests(acc, gyr, am, jerk, knock, dt, R):
    n = len(acc)
    k = max(3, int(R['WINDOW'] / dt))
    quiet_raw = long_runs((np.abs(am - 9.76) < 0.35) & (np.linalg.norm(gyr, axis=1) < 0.15), int(0.25 / dt))
    g_c = np.median(am[quiet_raw]) if quiet_raw.any() else np.median(am)
    asm, gsm = smooth(acc, k), smooth(gyr, k)
    since = np.full(n, 1e9)
    last = None
    for i in range(n):
        if jerk[i] > R['JERK']:
            last = i
        if last is not None:
            since[i] = (i - last) * dt
    gyro_lim = np.where(since < R['RING'], R['GYRO_WOBBLE'], R['GYRO_TOL'])
    cand = long_runs((np.abs(np.linalg.norm(asm, axis=1) - g_c) < R['ACC_TOL']) &
                     (np.linalg.norm(gsm, axis=1) < gyro_lim), int(R['MIN_REST'] / dt))
    # pass 2: walk forward with a running speed (restarted at rests and knocks) to tell a pause from steady motion
    rest = np.zeros(n, bool)
    sure = int(R['SURE_REST'] / dt)
    u = None
    v = 0.0
    for i in range(n):
        if cand[i] and ((i > 0 and rest[i - 1]) or abs(v) < R['SPEED_GATE'] or cand[i:i + sure].all()):
            rest[i] = True
        if rest[i]:
            u = asm[i] / np.linalg.norm(asm[i])
            v = 0.0
            continue
        if u is None:
            u = asm[i] / np.linalg.norm(asm[i])
        u = turn(u, gyr[i], dt)
        u /= np.linalg.norm(u)
        v = 0.0 if (knock[i] and not R.get('_no_knock_reset')) else v + (acc[i] @ u - g_c) * dt
    if not R.get('_knock_in_rest'):   # a knock is never part of a rest: its speed change is where the sum goes wrong
        rest[knock] = False
    rest = long_runs(rest, int(R['MIN_REST'] / dt))
    # a bar at rest does not knock into anything: a short quiet stretch that runs into a knock (ending
    # within HOVER before it, or running through it) with a rest after the knock was the bar being set
    # down slowly; the rest starts after the knock
    hover = int(R['HOVER'] / dt)
    for ks, ke in spans(knock):
        for s1, e1 in spans(rest):
            if s1 < ks and e1 > ks - hover:
                if (min(e1, ks) - s1) * dt < R['SURE_REST'] and rest[ke:ke + hover].any():
                    rest[s1:min(e1, ke)] = False
                break
    return long_runs(rest, int(R['MIN_REST'] / dt)), asm, g_c


def calibrate(acc, gyr, rest, dt, R):
    """Gravity's size from the first rest (the bar on the floor before the first rep), its quiet readings only."""
    sp = spans(rest)
    if not sp:
        return float(np.median(np.linalg.norm(acc, axis=1))), None
    s, e = sp[0]
    qi = np.arange(s, e)[np.linalg.norm(gyr[s:e], axis=1) < R['CAL_GYRO']]
    if len(qi) < int(0.15 / dt):
        qi = np.arange(s, e)
    g0 = float(np.linalg.norm(acc[qi].mean(0)))
    return g0, dict(start=int(s), end=int(e), used=len(qi), g=g0)


def up_direction(acc, gyr, asm, rest, dt, R):
    n = len(acc)
    kp = dt / R['TAU']
    ahat = acc / np.linalg.norm(acc, axis=1)[:, None]
    i0 = int(np.argmax(rest)) if rest.any() else 0
    F = np.zeros((n, 3))
    B = np.zeros((n, 3))
    u = asm[i0] / np.linalg.norm(asm[i0])
    for i in range(n):
        u = turn(u, gyr[i], dt)
        if rest[i]:
            u = u + kp * (ahat[i] - u)
        u = u / np.linalg.norm(u)
        F[i] = u
    for i in range(n - 1, -1, -1):
        if rest[i]:
            u = u + kp * (ahat[i] - u)
            u = u / np.linalg.norm(u)
        B[i] = u
        u = turn(u, -gyr[i], dt)
        u = u / np.linalg.norm(u)
    U = 0.5 * (F + B)
    for s, e in spans(~rest):
        if s > 0 and e < n:
            w = ((np.arange(s, e) - s + 1) / (e - s + 1))[:, None]
            U[s:e] = (1 - w) * F[s:e] + w * B[s:e]
        elif s > 0:
            U[s:e] = F[s:e]
        else:
            U[s:e] = B[s:e]
    return U / np.linalg.norm(U, axis=1)[:, None]


def speed(av, rest, jerk, dt, R):
    n = len(av)
    v = np.zeros(n)
    how = {}
    for s, e in spans(~rest):
        vf = np.cumsum(av[s:e]) * dt
        if s == 0:                      # head: before the first rest; ends at a rest, so sum it backward
            v[s:e] = vf - vf[-1]
            how[int(s)] = 'head'
            continue
        if e == n:                      # tail: no rest after it, nothing to correct with
            v[s:e] = vf
            how[int(s)] = 'tail'
            continue
        w = np.where(jerk[s:e] > R['JERK'], jerk[s:e] ** 2, 0.0)
        if R.get('_even'):
            w = w * 0
        how[int(s)] = 'at its knocks'
        if w.sum() == 0:
            w = np.ones(e - s)
            how[int(s)] = 'evenly'
        W = np.cumsum(w)
        v[s:e] = vf - vf[-1] * W / W[-1]
    return v, how


def inner_turns(h, thr):
    """Indices of the alternating lowest and highest points inside h (h[0] and h[-1] are the rests at either
    end of a move), each at least thr from the point before it and from the point after it."""
    pts = []
    prev = 0                       # the last accepted point (the rest at the start)
    lo = hi = 0
    direction = 0
    for i in range(1, len(h)):
        if h[i] > h[hi]:
            hi = i
        if h[i] < h[lo]:
            lo = i
        if direction >= 0 and h[hi] - h[i] >= thr:
            if hi != prev and h[hi] - h[prev] >= thr:
                pts.append((hi, 'top'))
                prev = hi
            direction, lo = -1, i
        elif direction <= 0 and h[i] - h[lo] >= thr:
            if lo != prev and h[prev] - h[lo] >= thr:
                pts.append((lo, 'touch'))
                prev = lo
            direction, hi = 1, i
    if pts and abs(h[-1] - h[pts[-1][0]]) < thr:
        pts.pop()
    return pts


def stops(hgt, rest, R):
    """Where the bar stops, in order: every rest (its mean height), and between two rests every lowest point
    it comes back up from without resting (a touch-and-go bottom) and every highest point it comes back
    down from without resting (a top with no pause)."""
    out = []
    sp = spans(rest)
    for k, (s, e) in enumerate(sp):
        out.append(dict(i=int(s), j=int(e), height=float(hgt[s:e].mean()), kind='rest'))
        if k + 1 < len(sp):
            a, b = e, sp[k + 1][0]
            if b - a < 3:
                continue
            for i, kind in inner_turns(np.r_[hgt[s:e].mean(), hgt[a:b], hgt[b:sp[k + 1][1]].mean()], R['REP_MIN_M']):
                if 1 <= i <= b - a:
                    out.append(dict(i=a + i - 1, j=a + i, height=float(hgt[a + i - 1]), kind=kind))
    return out


def find_reps(hgt, v, rest, knock_groups, rate, R):
    st = stops(hgt, rest, R)
    if len(st) < 2:
        return []
    moves = [(st[k], st[k + 1], st[k + 1]['height'] - st[k]['height']) for k in range(len(st) - 1)]
    big = max(abs(m[2]) for m in moves)
    keep = max(R['REP_MIN_M'], R['REP_REL'] * big)
    knock_starts = [s for s, e in knock_groups]
    reps = []
    for k, (A, B, d) in enumerate(moves):
        if d < keep:
            continue
        lo, end = A['j'] - 1, B['i']                 # from the end of the bottom stop to the start of the top one
        pk = lo + int(np.argmax(v[lo:end + 1]))
        s = lo
        for i in range(pk, lo - 1, -1):
            if v[i] <= 0.02:
                s = i
                break
        e = end
        for i in range(pk, end + 1):
            if v[i] <= 0.02:
                e = i
                break
        e = max(e, s + 1)
        lifted = float(hgt[e] - hgt[s])
        secs = (e - s) / rate
        nxt = moves[k + 1] if k + 1 < len(moves) and -moves[k + 1][2] >= keep else None
        if A['kind'] == 'rest':
            started = 'from a rest'
            if any(A['i'] - int(0.5 * rate) <= ks <= A['i'] for ks in knock_starts):
                started = ('from a rest after a hard set-down' if (A['j'] - A['i']) / rate >= R['SURE_REST']
                           else 'touch with a short pause')
        else:
            started = 'touch-and-go'
        notes = [started]
        inside = [ks for ks in knock_starts if s + int(0.15 * rate) < ks < e - int(0.05 * rate)]
        if inside:
            notes.append('a knock during the lift: doubtful')
        if B['kind'] != 'rest':
            notes.append('no rest at the top')
        reps.append(dict(start=int(s), end=int(e), bottom=A['height'], top=B['height'], net=d,
                         highest=float(hgt[lo:B['j']].max()) - A['height'], lifted=lifted, seconds=secs,
                         mean=lifted / secs if secs > 0 else 0.0, peak=float(v[s:e + 1].max()),
                         lowering=-nxt[2] if nxt else None, notes=notes, sure=not inside and B['kind'] == 'rest'))
    return reps


def analyze(h, rate, acc, gyr, rules=None):
    R = dict(RULES)
    if rules:
        R.update(rules)
    dt = 1.0 / rate
    bias, bias_from = gyro_bias(gyr, dt)
    if R.get('_bias_v1'):            # the first version's way: the mean over hand-held quiet moments
        q = long_runs((np.linalg.norm(gyr, axis=1) < 0.12) & (np.abs(np.linalg.norm(acc, axis=1) - 9.76) < 0.3), int(0.15 * rate))
        bias = gyr[q].mean(0) if q.any() else bias
    g = gyr - bias
    am = np.linalg.norm(acc, axis=1)
    jerk, knock, groups = find_knocks(am, dt, R)
    rest, asm, g_c = find_rests(acc, g, am, jerk, knock, dt, R)
    g0, cal = calibrate(acc, g, rest, dt, R)
    if R.get('_g0_median'):
        g0 = float(g_c)
    if R.get('_g0_shift'):
        g0 += R['_g0_shift']
    U = up_direction(acc, g, asm, rest, dt, R)
    av = np.einsum('ij,ij->i', acc, U) - g0
    av[rest] = 0.0
    v, how = speed(av, rest, jerk, dt, R)
    hgt = np.cumsum(v) * dt
    base = float(hgt[cal['start']:cal['end']].mean()) if cal else 0.0
    hgt = hgt - base                       # heights from the first rest (the floor)
    reps = find_reps(hgt, v, rest, groups, rate, R)
    rest_list = []
    for s, e in spans(rest):
        hard = any(s - int(0.5 * rate) <= ks <= s for ks, _ in groups)
        rest_list.append(dict(start=int(s), end=int(e), height=float(hgt[s:e].mean()),
                              g=float(np.linalg.norm(acc[s:e].mean(0))),
                              wobble=float(np.sqrt((g[s:e] ** 2).sum(1).mean())), after_knock=hard,
                              calibration=bool(cal and s == cal['start'])))
    return dict(rules=R, bias=bias, bias_from=bias_from, g0=g0, calibration=cal, still=rest, knock=knock,
                knocks=groups, az=av, v=v, h=hgt, reps=reps, rests=rest_list, how=how, rate=rate)


# ------------------------------------------------------------------ output
