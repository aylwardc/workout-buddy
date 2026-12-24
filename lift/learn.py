#!/usr/bin/env python3


import json
import math
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

FS = 25.0              # the pattern layer works at 25 readings a second: a rep's shape has nothing faster than 3 a second
TAU_V = float(os.environ.get('LEARN_TAU', '2.0'))           # s: the speed is summed with a slow leak (forgets at this pace), so a sensor offset cannot build up;
                       # a 6 s rep cycle keeps 90 % of its size through it
LOWPASS_S = 0.12       # s: readings averaged over this (twice) before going to 25 a second: removes the magnet's rattle
SIGNAL = os.environ.get('LEARN_SIGNAL', 'leak')
CYC_MULT = float(os.environ.get('LEARN_CYC', '1'))
DIR_MAX_DEG = 45.0     # the motion's main direction is used in place of "up" when it is more than this from up


# ------------------------------------------------------------------ small arithmetic (all of it plain loops on the stick)
def box(x, k):
    """Moving average over k readings (centred), on a 1-D or n x c array."""
    k = max(1, int(k))
    if k == 1:
        return np.asarray(x, float).copy()
    c = np.ones(k) / k
    x = np.asarray(x, float)
    if x.ndim == 1:
        return np.convolve(np.pad(x, (k // 2, k - 1 - k // 2), mode='edge'), c, 'valid')
    return np.stack([box(x[:, i], k) for i in range(x.shape[1])], 1)


def leaky_sum(x, dt, tau):
    """Sum of x*dt that forgets at the pace tau (a first-order high-pass of the speed): plain recursion."""
    a = math.exp(-dt / tau)
    y = np.empty_like(np.asarray(x, float))
    s = np.zeros(x.shape[1:]) if np.ndim(x) > 1 else 0.0
    for i in range(len(x)):
        s = a * s + x[i] * dt
        y[i] = s
    return y


def resample(x, n):
    """x (1-D) stretched or squeezed to n points by straight lines between readings."""
    x = np.asarray(x, float)
    if len(x) == n:
        return x.copy()
    if len(x) < 2:
        return np.full(n, x[0] if len(x) else 0.0)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)


def zn(x):
    """Zero mean, unit length (for a correlation)."""
    x = np.asarray(x, float) - np.mean(x)
    s = float(np.sqrt((x * x).sum()))
    return x / s if s > 1e-12 else x * 0


def peaks(x, mind, floor):
    """Local tops of x at least `floor` prominent (height over the higher of the lowest points on the way to a higher
    top on either side), at least `mind` readings apart (the more prominent wins). [(index, prominence)] in time order."""
    x = np.asarray(x, float)
    n = len(x)
    out = []
    for i in range(1, n - 1):
        if not (x[i] >= x[i - 1] and x[i] > x[i + 1]):
            continue
        l, lmin = i, x[i]
        while l > 0 and x[l - 1] <= x[i]:
            l -= 1
            lmin = min(lmin, x[l])
        r, rmin = i, x[i]
        while r < n - 1 and x[r + 1] <= x[i]:
            r += 1
            rmin = min(rmin, x[r])
        p = x[i] - max(lmin if l > 0 else -np.inf, rmin if r < n - 1 else -np.inf)
        if not np.isfinite(p):
            p = x[i] - min(lmin, rmin)
        if p >= floor:
            out.append((i, float(p)))
    out.sort(key=lambda t: -t[1])
    kept = []
    for i, p in out:
        if all(abs(i - j) >= mind for j, _ in kept):
            kept.append((i, p))
    return sorted(kept)


def acf_period(s, fs, lo_s=0.8, hi_s=10.0):
    """The motion's own repeat time: the first strong top of its autocorrelation (within 80 % of the strongest), or None."""
    x = np.asarray(s, float) - np.mean(s)
    n = len(x)
    if n < 4:
        return None
    f = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:n]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    lo, hi = int(lo_s * fs), min(n - 1, int(hi_s * fs))
    pk = [i for i in range(lo + 1, hi - 1) if ac[i] >= ac[i - 1] and ac[i] > ac[i + 1] and ac[i] > 0.1]
    if not pk:
        return None
    best = max(ac[i] for i in pk)
    return next(i for i in pk if ac[i] >= 0.8 * best) / fs


# ------------------------------------------------------------------ the physics layer (the same for every exercise)
def direction_speed(speed, acceleration, fs):
    """Use instantaneous up to orient a strongly reversed fixed axis.

    Keep the main-axis signal when vertical energy is weak (e.g. horizontal
    travel). Center both signals so drift offsets cannot decide the sign.
    The stick mirrors this test in lift_learn.h.
    """
    if len(speed) < 2 or not np.isfinite(fs) or fs <= 0:
        return speed
    vertical = leaky_sum(acceleration, 1.0 / fs, TAU_V).astype(speed.dtype, copy=False)
    x, y = speed - speed.mean(), vertical - vertical.mean()
    # Correct only polarity. Substituting the vertical waveform can move
    # turnarounds and make previously measurable reps fail the travel check.
    return -speed if x @ y < -0.25 * max(x @ x, y @ y) else speed


def physics(acc, gyr, rate, U, g0, fall_i=None):
    """From analyze.py's own first steps (orientation from the gyroscope and gravity: U, "up" in the stick's axes at every
    reading; gravity's size g0), the readings the pattern layer and the per-cycle measuring use. Nothing here knows what
    the exercise looks like. Returns a dict:
      fs, step       the pattern layer's rate (about 25 a second) and how many readings make one
      up_acc         acceleration along up (gravity taken out), m/s^2, at the full rate (for the per-cycle measuring)
      a              the same, smoothed, at fs
      s              the pattern signal at fs: speed along the motion's main direction, summed with a slow leak (m/s)
      reversed_axis  original speed only if reoriented, for offline controls
      angle          degrees between that main direction and mean up
      dir_share      how much of the motion is along it (1 = all)
      end            readings used (a fall cuts the rest off)"""
    step = max(1, int(round(rate / FS)))
    fs = rate / step
    n = len(acc) if fall_i is None else int(fall_i)
    lin = acc[:n] - g0 * U[:n]
    up_acc = np.einsum('ij,ij->i', lin, U[:n])
    k = max(1, int(LOWPASS_S * rate))
    linf = box(box(lin, k), k)[::step]
    Ud = U[:n:step]
    a = np.einsum('ij,ij->i', linf, Ud)
    vel3 = leaky_sum(linf, 1 / fs, TAU_V)
    hp = vel3 - box(vel3, int(4 * fs))
    w, V = np.linalg.eigh(hp.T @ hp)
    d = V[:, -1]
    um = Ud.mean(0)
    um = um / (np.linalg.norm(um) or 1)
    c = float(d @ um)
    if c < 0:
        d, c = -d, -c
    angle = float(np.degrees(np.arccos(min(1.0, c))))
    # the speed: summed plainly, then the average over one repeat of the motion taken off. Over a whole cycle the bar
    # comes back to where it was, so a cycle's average speed is zero; what the average holds is the sensor's offset
    # and its slow drift (a constant offset and a straight-line drift are taken out exactly). A move that does not come
    # back (the pick-up) leaves a bump of its height divided by the cycle's time around it, nothing further away.
    P = acf_period(a, fs) or 2.5
    Wc = min(max(CYC_MULT * P, 1.5), 12.0)
    if angle < DIR_MAX_DEG:
        raw = np.cumsum(a) / fs
        how = 'up'
    else:
        raw = np.cumsum(linf @ d) / fs
        how = 'main direction'
    if SIGNAL == 'leak':
        s = leaky_sum(a if how == 'up' else linf @ d, 1 / fs, TAU_V)
    else:
        s = raw - box(raw, int(round(Wc * fs)))
    # Preserve the old fixed-axis input only for matched offline comparisons.
    axis = s
    if SIGNAL == 'leak' and how == 'main direction':
        s = direction_speed(axis, a, fs)
        if s is not axis:
            how = 'main direction (reoriented)'
    return dict(fs=fs, step=step, rate=rate, up_acc=up_acc, a=a, s=s, angle=angle,
                reversed_axis=axis if s is not axis else None,
                dir_share=float(w[-1] / max(w.sum(), 1e-12)), how=how, end=n, period=P, window=Wc)


# ------------------------------------------------------------------ the pattern layer: candidate readings of a recording
FLOORS = (0.06, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6)   # an event (a lift's top speed) must stand out by this share of the
                                                      # recording's large speeds (its 98th percentile): from "every
                                                      # wiggle" to "only the big moves"
EVENT_GAP = 0.35       # s: two lifts' top speeds are never closer than this (a brisk rep cycle is 1.5 s)
RUN_GAP = 2.0          # a spacing between two cycles more than this many times the middle one ends a run (a pause the
                       # length of a whole missed cycle: changing legs, a breath); analyze.py's RUN_GAP 3 is on the pause alone
W_SIZE, W_PACE, W_EXCL = 1.0, 0.7, 1.0
                            # more than his reps' size: pull-ups rested 1 to 4 s at the bottom)
T_MIN, T_MAX = 0.8, 8.0   # s: a cycle's window is the reps' middle spacing, kept within these


def window(s, i, n0, n1):
    """s from i-n0 to i+n1 (edges repeated where the recording ends)."""
    pad = max(n0, n1) + 1
    x = np.pad(s, (pad, pad), mode='edge')
    return x[i - n0 + pad:i + n1 + pad]


def spacing(idx, fs):
    """(middle spacing in s, run breaks as indices into idx where a new run starts, within-run spacings)."""
    if len(idx) < 2:
        return None, [], []
    d = np.diff(idx) / fs
    G = float(np.median(d))
    if len(idx) >= 3:
        brk = [j + 1 for j, x in enumerate(d) if x > RUN_GAP * G]
    else:
        brk = []
    inner = [x for j, x in enumerate(d) if j + 1 not in brk]
    return G, brk, inner


def cycle_T(idx, fs):
    G, _, inner = spacing(idx, fs)
    T = float(np.median(inner)) if inner else (G or 2.0)
    return min(max(T, T_MIN), T_MAX)


def hump(w, fs):
    """The area of the one-way hump of speed at the window's centre (its distance, m), measured from the window's mean."""
    x = w - w.mean()
    c = len(x) // 2
    if x[c] <= 0:
        return 0.0
    a = c
    while a > 0 and x[a - 1] > 0:
        a -= 1
    b = c
    while b < len(x) - 1 and x[b + 1] > 0:
        b += 1
    return float(x[a:b + 1].sum() / fs)


def feats(s, fs, idx, T):
    """Each cycle's window (T long, centred on its anchor), its shape (zero mean, unit length), its swing of speed and the
    distance of its centre hump (the move's range): the two sizes a repeat keeps."""
    h = int(T * fs / 2)
    W = np.array([window(s, i, h, h) for i in idx]) if len(idx) else np.zeros((0, 2 * h))
    Z = np.array([zn(w) for w in W]) if len(idx) else W
    amp = W.max(1) - W.min(1) if len(idx) else np.zeros(0)
    area = np.array([hump(w, fs) for w in W])
    return W, Z, amp, area


def size_like(a1, d1, a0, d0):
    """How alike two sizes are (1 = the same): the smaller ratio of the speed swings times that of the ranges."""
    r1 = min(a1 / max(a0, 1e-9), a0 / max(a1, 1e-9))
    r2 = min(d1 / max(d0, 1e-9), d0 / max(d1, 1e-9)) if d0 > 0 and d1 > 0 else 0.5
    return r1 * r2


def block_score(s, fs, idx):
    """How regular a series of cycles is (1 is perfect): their shapes alike, their sizes alike, their pace even."""
    if len(idx) < 2:
        return dict(score=0.5, shape=1.0, size_cv=0.0, pace_cv=0.0, T=2.0)
    T = cycle_T(idx, fs)
    W, Z, amp, area = feats(s, fs, idx, T)    # (the swing of speed: no offset of the slowly-summed speed enters it)
    tot = Z.sum(0)
    loo = [float(zn(tot - z) @ z) for z in Z]
    size_cv = 0.5 * float(np.std(amp) / max(np.mean(amp), 1e-6)) + 0.5 * float(np.std(area) / max(np.mean(area), 1e-6))
    _, _, inner = spacing(idx, fs)
    pace_cv = float(np.std(inner) / np.mean(inner)) if len(inner) >= 2 else 0.0
    shape = 0.5 * float(np.mean(loo)) + 0.5 * float(np.min(loo))
    return dict(score=shape - W_SIZE * size_cv - W_PACE * pace_cv, shape=float(np.mean(loo)), worst=float(np.min(loo)),
                size_cv=size_cv, pace_cv=pace_cv, T=T)


def sims(s, fs, idx, others, T):
    """How well each of `others` fits the cycle that `idx` make: shape correlation with their average, times how alike
    its sizes are to their middle ones. Also returns the members' own (leave-one-out) fits."""
    W, Z, amp, area = feats(s, fs, idx, T)
    ma, md = float(np.median(amp)), float(np.median(area))
    tot = Z.sum(0)
    own = [float(zn(tot - z) @ z) * size_like(a_, d_, ma, md) for z, a_, d_ in zip(Z, amp, area)]
    t = zn(tot)
    W2, Z2, amp2, area2 = feats(s, fs, list(others), T)
    fit = [float(t @ z) * size_like(a_, d_, ma, md) for z, a_, d_ in zip(Z2, amp2, area2)]
    return own, fit


def contrast(s, fs, idx, others, T):
    """How much better than the worst member the best-fitting left-out event fits: 0 when every left-out event fits
    worse (a reading that leaves out a better repeat than one it keeps is the wrong reading)."""
    if not others:
        return 0.0
    own, fit = sims(s, fs, idx, others, T)
    return max(0.0, max(fit) - min(own))


def readings(P, N=None, sign=1, groups=(1, 2)):
    """Every honest reading the pattern layer can give of one recording: at each event floor, every unbroken series of
    events (each event is one cycle, or two events are one cycle: a two-part lift such as a clean and press) is a reading
    of the set, the events before it a lead-in, those after it a put-down. With N given, only readings of N cycles.
    Returns a list of dicts sorted best first (score), each with: idx (each cycle's anchor: its first lift's top speed,
    in readings at fs), count, floor, group, lead (events before), tail (after), and the regularity numbers."""
    s = sign * P['s']
    fs = P['fs']
    ref = float(np.percentile(np.abs(s), 98)) or 1.0
    out = []
    seen = set()
    base = [i for i, _ in peaks(s, int(EVENT_GAP * fs), FLOORS[0] * ref)]
    for fl in FLOORS:
        ev = [i for i, _ in peaks(s, int(EVENT_GAP * fs), fl * ref)]
        for g in groups:
            if g > 1 and len(ev) < 2 * g:
                continue
            sizes = [N] if N is not None else range(2, len(ev) // g + 1)
            for n in sizes:
                if n is None or n < 1 or n * g > len(ev):
                    continue
                for a in range(0, len(ev) - n * g + 1):
                    if g > 1 and a % 1:
                        continue
                    blk = ev[a:a + n * g]
                    idx = blk[::g]
                    key = (tuple(blk), g)
                    if key in seen:
                        continue
                    seen.add(key)
                    sc = block_score(s, fs, idx) if n >= 2 else dict(score=0.3, shape=1.0, worst=1.0, size_cv=0.0,
                                                                     pace_cv=0.0, T=2.0)
                    if g > 1:
                        # the two parts of a cycle must come in the same order and spacing every time
                        part = [(blk[j * g + 1] - blk[j * g]) / fs for j in range(n)]
                        sc['score'] -= 0.5 * float(np.std(part) / max(np.mean(part), 1e-6))
                        sc['score'] -= 0.05       # one move per cycle is the plainer reading: preferred when equal
                    if n >= 2:
                        sc['contrast'] = contrast(s, fs, idx, [e for e in base if not any(abs(e - x) <= int(
                            EVENT_GAP * fs) for x in blk)], sc['T'])
                        sc['score'] -= W_EXCL * sc['contrast']
                    out.append(dict(sc, idx=list(idx), events=list(blk), count=n, floor=fl, group=g, sign=sign,
                                    lead=ev[:a], tail=ev[a + n * g:], all=ev))
    out.sort(key=lambda r: -r['score'])
    return out


def best_fits(P, N, sign=1, floor=0.08, iters=6):
    """The N events of a recording that fit one another best: the reading where the repeats are the N most alike moves
    and everything else (a lead-in, a pick-up, a put-down) is what fits worse. Start from the event whose N-1 nearest
    look-alikes are closest, take the N best fits to their average, and repeat until the choice stops changing.
    Returns (anchors in time order, T, members' fits, the best left-out fit) or None."""
    s = sign * P['s']
    fs = P['fs']
    ref = float(np.percentile(np.abs(s), 98)) or 1.0
    ev = [i for i, _ in peaks(s, int(EVENT_GAP * fs), floor * ref)]
    if N < 1 or len(ev) < N:
        return None
    T = min(max(P.get('period') or 2.5, T_MIN), T_MAX)
    chosen = None
    for _ in range(iters):
        W, Z, amp, area = feats(s, fs, ev, T)
        if chosen is None:
            C = Z @ Z.T
            R = np.array([[size_like(amp[i], area[i], amp[j], area[j]) for j in range(len(ev))] for i in range(len(ev))])
            S = np.clip(C, 0, None) * R
            if N == 1:
                seed = [int(np.argmax(amp))]
            else:
                near = [np.sort(S[k])[::-1][1:N].mean() for k in range(len(ev))]
                k0 = int(np.argmax(near))
                seed = [k0] + list(np.argsort(-S[k0])[1:N])
            use = seed
        else:
            use = chosen
        tmpl, ma, md = zn(Z[use].sum(0)), float(np.median(amp[use])), float(np.median(area[use]))
        fit = (Z @ tmpl) * np.array([size_like(a_, d_, ma, md) for a_, d_ in zip(amp, area)])
        new = sorted(np.argsort(-fit)[:N].tolist())
        idx = [ev[k] for k in new]
        T1 = cycle_T(idx, fs) if N >= 2 else T
        if new == chosen and abs(T1 - T) < 0.05:
            break
        chosen, T = new, T1
    left = [fit[k] for k in range(len(ev)) if k not in chosen]
    return dict(idx=[ev[k] for k in chosen], T=T, fits=[float(fit[k]) for k in chosen],
                left=float(max(left)) if left else None, all=ev, floor=floor, sign=sign)


# ------------------------------------------------------------------ the profile: a learned cycle, slid along the recording
TEMPLATE_N = 32        # points in a profile's cycle shape (a 2 s cycle at 25 a second is 50 readings; 32 keep its shape)
STRETCH = (0.6, 0.75, 0.9, 1.0, 1.15, 1.35, 1.6)   # how much slower or faster than the learned cycle a rep may be
                                                    # (a grinding last rep takes up to 1.6 times as long; a fresh one 0.6)


def ncc_scan(s, tmpl, L):
    """Correlation of the template (stretched to L readings) with s centred at every reading: plain multiply-and-add.
    Returns an array the length of s (0 near the ends)."""
    n = len(s)
    out = np.zeros(n)
    if L < 4 or L >= n:
        return out
    t = zn(resample(tmpl, L))
    # sliding sums for the window's mean and length (the stick would keep running sums)
    c1 = np.concatenate([[0.0], np.cumsum(s)])
    c2 = np.concatenate([[0.0], np.cumsum(s * s)])
    dot = np.correlate(s, t, 'valid')          # sum over the window of s * t (t has zero mean)
    m = len(dot)
    sm = c1[L:L + m] - c1[:m]
    sq = c2[L:L + m] - c2[:m]
    var = np.maximum(sq - sm * sm / L, 1e-12)
    r = dot / np.sqrt(var)
    h = L // 2
    out[h:h + m] = r
    return out


def scan(s, fs, prof):
    """The best correlation over the stretches at each reading, and which stretch gave it."""
    best = np.full(len(s), -1.0)
    k_at = np.zeros(len(s))
    for k in STRETCH:
        L = int(round(k * prof['T'] * fs))
        r = ncc_scan(s, np.array(prof['shape']), L)
        better = r > best
        best[better] = r[better]
        k_at[better] = k
    return best, k_at


def swing(s, i, L):
    w = window(s, i, L // 2, L - L // 2)
    return float(w.max() - w.min())


def detections(P, prof):
    """Every place the learned cycle fits at least a little (correlation over 0.3), each with how well it fits (q: shape
    times sizes, fit_q); of two closer than half a cycle (at the larger of their two stretches) the better fit is kept.
    [(reading at fs, correlation, stretch, swing, q)] in time order."""

    # make_profile tries hundreds of limits, and none of them changes where the cycle fits (exact, only faster)
    ck = (prof.get('sign', 1), prof['T'], tuple(prof['shape']), prof['range']['mid'], prof['swing']['mid'])
    memo = P.setdefault('_det', {})
    if ck in memo:
        return list(memo[ck])
    s = prof.get('sign', 1) * P['s']
    fs = P['fs']
    sc, k_at = scan(s, fs, prof)
    out = []
    # every local top (peaks(sc, 1, 0.0) keeps them all: a top's prominence is never below 0), found the quick way
    tops = [i for i in range(1, len(sc) - 1) if sc[i] >= sc[i - 1] and sc[i] > sc[i + 1]]
    for i in tops:
        if sc[i] < 0.3:
            continue
        L = int(round(k_at[i] * prof['T'] * fs))
        d = (i, float(sc[i]), float(k_at[i]), swing(s, i, L))
        out.append(d + (fit_q(P, prof, d),))
    out.sort(key=lambda d: -d[4])
    kept = []
    for d in out:
        if all(abs(d[0] - e[0]) >= 0.5 * prof['T'] * fs * max(d[2], e[2]) for e in kept):
            kept.append(d)
    memo[ck] = sorted(kept)
    return list(memo[ck])


def cut(s, fs, idx, T):
    """Each cycle (T long around its anchor) at TEMPLATE_N points, zero mean, unit length."""
    h = int(round(T * fs / 2))
    return np.array([zn(resample(window(s, i, h, h), TEMPLATE_N)) for i in idx])


def make_profile(name, labelled):
    """A profile from ALL the labelled sets of one exercise. labelled: [dict(P=physics, idx=anchors, sign=..., rec=name,
    reps=N, runs=[...])] (every set read the same way round). The shape is the average cycle; how much each point varies
    is kept beside it; the limits (how well a cycle must fit, how far its size may be from the middle) are chosen so that
    the labelled sets are counted right with the widest margin."""
    sign = labelled[0]['sign']
    Ts = [cycle_T(L['idx'], L['P']['fs']) if len(L['idx']) >= 2 else 2.0 for L in labelled]
    T = float(np.median(Ts))
    cyc = np.vstack([cut(sign * L['P']['s'], L['P']['fs'], L['idx'], T) for L in labelled])
    shape = zn(cyc.mean(0))
    spread = cyc.std(0) / max(float(np.abs(cyc.mean(0)).max()), 1e-9)
    amps, areas, gaps = [], [], []
    for L in labelled:
        W, Z, amp, area = feats(sign * L['P']['s'], L['P']['fs'], L['idx'], T)
        amps += list(amp)
        areas += list(area)
        if len(L['idx']) >= 2:
            gaps += list(np.diff(L['idx']) / L['P']['fs'])
    prof = dict(version=1, name=name, sign=int(sign), T=round(T, 3), shape=[round(float(x), 4) for x in shape],
                spread=[round(float(x), 3) for x in spread],
                swing=dict(mid=float(np.median(amps)), lo=float(min(amps)), hi=float(max(amps))),
                range=dict(mid=float(np.median(areas)), lo=float(min(areas)), hi=float(max(areas))),
                spacing=dict(mid=float(np.median(gaps)) if gaps else T, lo=float(min(gaps)) if gaps else T))
    # the limits, from how every detection in the labelled sets scores
    rows = []
    for L in labelled:
        fs = L['P']['fs']
        ds = detections(L['P'], prof)
        best = {}
        for j, d in enumerate(ds):          # each labelled cycle is matched by its nearest detection only
            near = min(L['idx'], key=lambda i: abs(d[0] - i))
            if abs(d[0] - near) <= 0.35 * T * fs and (near not in best or abs(ds[best[near]][0] - near) > abs(d[0] - near)):
                best[near] = j
        for j, d in enumerate(ds):
            rows.append((d[4], j in best.values(), L['rec'], d[0]))
    reps_q = sorted(q for q, r, *_ in rows if r)
    other_q = sorted(q for q, r, *_ in rows if not r)
    # the limit: of the limits that count the labelled sets right (with the lead-in and put-down they imply), the one
    # standing furthest from any cycle's fit; the "third of the way up" limit is tried first (choose_threshold)
    first, margin = choose_threshold(reps_q, other_q)
    qs = sorted(set(reps_q + other_q))
    tries = [first] + [(x + y) / 2 for x, y in zip(qs[:-1], qs[1:])]
    best = None
    for t in tries:
        trial = dict(prof, fit_min=t)
        trial.update(ends_rules(labelled, trial))
        err = sum(abs(len(count(L['P'], trial)['idx']) - L['reps']) for L in labelled)
        room = min([abs(q - t) for q in qs] + [1.0])
        rank = (err, 0 if t == first else 1, -room)
        if best is None or rank < best[0]:
            best = (rank, t, trial)
    (err, _, room), thr, trial = best
    prof.update(fit_min=math.floor(thr * 1e4) / 1e4, margin=round(margin if thr == first else -room, 4),
                lead_in=trial['lead_in'], put_down=trial['put_down'])
    prof['runs'] = [L.get('runs') or [L['reps']] for L in labelled]
    return prof


def ends_rules(labelled, prof):
    """What the limit alone leaves wrong at the ends of the labelled sets: a lead-in (a move into position that fits like
    a rep and stands apart before the reps) or a put-down that does; learned as "this many, set apart by this gap"."""
    lead, tail = [], []
    for L in labelled:
        fs = L['P']['fs']
        T = prof['T']
        got = [d[0] for d in detections(L['P'], prof) if d[4] >= prof['fit_min']]
        first, last = min(L['idx']), max(L['idx'])
        before = [g for g in got if g < first - 0.35 * T * fs]
        after = [g for g in got if g > last + 0.35 * T * fs]
        if before:
            lead.append(dict(n=len(before), gap=(first - before[-1]) / fs / prof['spacing']['mid']))
        if after:
            tail.append(dict(n=len(after), gap=(after[0] - last) / fs / prof['spacing']['mid']))
    return dict(lead_in=dict(n=max(x['n'] for x in lead), gap=round(min(x['gap'] for x in lead), 2)) if lead else None,
                put_down=dict(n=max(x['n'] for x in tail), gap=round(min(x['gap'] for x in tail), 2)) if tail else None)


def choose_threshold(reps_q, other_q):
    """The fit a cycle needs: between the worst-fitting rep and the best-fitting other move of the labelled sets. When
    they are apart, the limit sits a third of the way up from the others (a rep done differently fits less well than the
    ones learned from; a move that is not a rep rarely fits better than the best non-rep seen). When they overlap, the
    limit that counts the most cycles right, the rest is left to the lead-in / put-down rule."""
    if not reps_q:
        return 0.5, 0.0
    lo_rep = reps_q[0]
    hi_oth = max([q for q in other_q if q < 0.999], default=None)
    if hi_oth is None:
        return 0.6 * lo_rep, lo_rep
    if hi_oth < lo_rep:
        return hi_oth + (lo_rep - hi_oth) / 3, lo_rep - hi_oth
    best = None
    for t in sorted(set(reps_q + other_q)):
        err = sum(q < t for q in reps_q) + sum(q >= t for q in other_q)
        if best is None or err < best[0]:
            best = (err, t)
    return best[1], 0.0


def fit_q(P, prof, d):
    """How well one detection fits the profile: its shape correlation times how alike its range is to the profile's (the
    distance of its centre move: a repeat keeps its range when it is done slower or heavier) and, more softly (square
    root), how alike its swing of speed is (a slower rep's speed falls: 1.4 times slower still fits 0.85 on speed)."""
    s = prof['sign'] * P['s']
    fs = P['fs']
    i, c, k, sw = d[:4]
    L = int(round(k * prof['T'] * fs))
    w = window(s, i, L // 2, L - L // 2)
    ar = hump(w, fs)
    m = prof['range']['mid']
    rr = min(ar / max(m, 1e-9), m / max(ar, 1e-9)) if ar > 0 else 0.0
    ms = prof['swing']['mid']
    sr = min(sw / max(ms, 1e-9), ms / max(sw, 1e-9))
    return c * rr * math.sqrt(sr)


def count(P, prof):
    """The profile-driven count: every detection that fits at least fit_min, less a lead-in and a put-down where the
    profile has learned one. Returns dict(idx (anchors), dets, dropped, fits)."""
    fs = P['fs']
    ds = [(d, d[4]) for d in detections(P, prof)]
    got = [(d, q) for d, q in ds if q >= prof['fit_min']]
    dropped = []
    sp = prof['spacing']['mid'] * fs
    li = prof.get('lead_in')
    if li and len(got) > li['n']:
        for _ in range(li['n']):
            if len(got) >= 2 and (got[1][0][0] - got[0][0][0]) >= 0.6 * li['gap'] * sp:
                dropped.append(('lead-in', got.pop(0)))
            else:
                break
    pd = prof.get('put_down')
    if pd and len(got) > pd['n']:
        for _ in range(pd['n']):
            if len(got) >= 2 and (got[-1][0][0] - got[-2][0][0]) >= 0.6 * pd['gap'] * sp:
                dropped.append(('put-down', got.pop()))
            else:
                break
    # partial reps: a move with the cycle's shape (correlation 0.85 or more) but well short of its range (30 to 75 %),
    # standing apart from the counted ones: shown as a partial rep, not counted (as analyze.py's PARTIAL)
    partial = []
    for d, q in ds:
        if q >= prof['fit_min'] or d[1] < 0.85:
            continue
        L = int(round(d[2] * prof['T'] * fs))
        ar = hump(window(prof['sign'] * P['s'], d[0], L // 2, L - L // 2), fs)
        rr = ar / max(prof['range']['mid'], 1e-9)
        if 0.3 <= rr < 0.75 and all(abs(d[0] - g[0][0]) >= 0.5 * prof['T'] * fs * d[2] for g in got) and \
                got and got[0][0][0] < d[0] < got[-1][0][0]:
            partial.append(d[0])
    return dict(idx=[d[0] for d, q in got], fits=[q for d, q in got], dets=ds, dropped=dropped, partial=partial)


# ------------------------------------------------------------------ the learner's search
def anchors_from_spans(P, spans_fs):
    """v3.2's lifts (start, end at fs) as anchors: the top speed inside each lift."""
    s = P['s']
    out = []
    for a, b in spans_fs:
        a, b = int(max(0, a)), int(min(len(s) - 1, max(b, a + 1)))
        out.append(a + int(np.argmax(s[a:b + 1])))
    return out


def judge(P, idx, sign=1):
    """One common score for a reading (anchors): regularity minus how well a left-out event fits."""
    s = sign * P['s']
    fs = P['fs']
    sc = block_score(s, fs, idx)
    ref = float(np.percentile(np.abs(s), 98)) or 1.0
    base = [i for i, _ in peaks(s, int(EVENT_GAP * fs), FLOORS[0] * ref)]
    others = [e for e in base if not any(abs(e - x) <= int(0.3 * sc['T'] * fs) for x in idx)]
    sc['contrast'] = contrast(s, fs, idx, others, sc['T']) if len(idx) >= 2 else 0.0
    sc['score'] -= W_EXCL * sc['contrast']
    return sc


def candidates(P, N, v32_spans=None, signs=(1, -1)):
    """Every reading of a recording that gives N cycles: [(how, sign, anchors)]."""
    out = []
    if v32_spans is not None and len(v32_spans) == N and N and 1 in signs:
        out.append(('the general method (v3.2)', 1, anchors_from_spans(P, v32_spans)))
    for sign in signs:
        b = best_fits(P, N, sign) if N else None
        if b:
            out.append(('the %d best-fitting moves%s' % (N, '' if sign > 0 else ', anchored on the other half'), sign,
                        b['idx']))
        for r in readings(P, N, sign)[:3]:
            out.append(('an unbroken series at floor %.2f%s%s' % (r['floor'], ', two moves a cycle' if r['group'] > 1 else '',
                                                                 '' if sign > 0 else ', anchored on the other half'),
                        sign, r['idx']))
    return [c for c in out if len(c[2]) == N]


def choose_reading(P, N, v32_spans=None, signs=(1, -1)):
    """The learner's search: of the readings that give N cycles, the most regular one. Returns a dict (idx, sign, how,
    score...) or one with 'idx' None and the nearest counts the readings give when none gives N."""
    best = None
    for how, sign, idx in candidates(P, N, v32_spans, signs):
        j = judge(P, sorted(idx), sign)
        if best is None or j['score'] > best['score'] + 1e-9:
            best = dict(j, idx=sorted(idx), sign=sign, how=how)
    if best is None:
        counts = sorted({r['count'] for r in readings(P, None, 1)})
        lo = max([c for c in counts if c < N], default=None)
        hi = min([c for c in counts if c > N], default=None)
        return dict(idx=None, nearest=(lo, hi))
    return best


# ------------------------------------------------------------------ per-cycle physics: speed and range inside a found cycle
MOVE_REL = 0.10        # as analyze.py: a lift's mean speed is over the part faster than this share of its peak


def cycle_bounds(idx, P, prof):


    st, n = P['step'], P['end']
    out = []
    for j, i in enumerate(idx):
        sp_prev = (i - idx[j - 1]) if j > 0 else ((idx[1] - i) if len(idx) > 1 else int(prof['spacing']['mid'] * P['fs']))
        sp_next = (idx[j + 1] - i) if j + 1 < len(idx) else sp_prev
        out.append((max(0, (i - sp_prev // 2) * st), min(n, (i + sp_next // 2) * st)))
    return out


def measure_cycle(up_acc, a, b, rate):
    """Speed and range of the lift inside one whole cycle, from the acceleration along up alone. Over a whole cycle the bar
    comes back to where it was, so its speed changes by nothing and it travels nothing in all: the first fixes the
    sensor's offset over the cycle (the acceleration's mean is taken out), the second the speed it started with (the
    summed speed's mean is taken out). Two facts, two unknowns; no rest is needed anywhere.
    Returns dict(start, end (full-rate readings), mean, peak, seconds, net (m)) of the lift (the up hump with the top
    speed), or None for a cycle too short to measure."""
    if b - a < int(0.4 * rate):
        return None
    dt = 1.0 / rate
    x = np.asarray(up_acc[a:b], float)
    v = np.cumsum(x - x.mean()) * dt
    v = v - v.mean()
    pk = int(np.argmax(v))
    if v[pk] <= 0:
        return None
    thr = max(0.02, MOVE_REL * float(v[pk]))
    la = pk
    while la > 0 and v[la - 1] > thr:
        la -= 1
    lb = pk
    while lb < len(v) - 1 and v[lb + 1] > thr:
        lb += 1
    lb += 1
    za, zb = pk, pk
    while za > 0 and v[za - 1] > 0:
        za -= 1
    while zb < len(v) - 1 and v[zb + 1] > 0:
        zb += 1
    secs = max(dt, (lb - la) * dt)
    return dict(start=a + la, end=a + lb, mean=float(v[la:lb].sum() * dt / secs), peak=float(v[pk]), seconds=secs,
                net=float(v[za:zb + 1].sum() * dt), v=v, a=a, b=b)


# ------------------------------------------------------------------ names, profiles and labels on disk (private)
PROFILES = os.environ.get('LIFT_PROFILES', os.path.join(HERE, 'profiles'))
LABELS = os.environ.get('LIFT_LABELS', os.path.join(HERE, 'labels.json'))
RECORDINGS = os.environ.get('LIFT_RECORDINGS', HERE)


def key(name):
    """An exercise name as a file name: lower case, words joined by '-' ("Incline Barbell Bench Press" ->
    "incline-barbell-bench-press"). Two spellings that differ only in case, spaces or signs are one exercise."""
    return '-'.join(re.findall(r'[a-z0-9]+', (name or '').lower()))[:60]


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            json.dump(obj, f, indent=1)
        os.replace(tmp, path)
    finally:
        os.umask(old)


def load_profile(name):
    if not key(name):
        return None
    p = os.path.join(PROFILES, key(name) + '.json')
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_profile(prof):
    _write_json(os.path.join(PROFILES, key(prof['name']) + '.json'), prof)


def all_profiles():
    out = []
    if os.path.isdir(PROFILES):
        for f in sorted(os.listdir(PROFILES)):
            if f.endswith('.json'):
                try:
                    out.append(json.load(open(os.path.join(PROFILES, f))))
                except (OSError, ValueError):
                    pass
    return out


def load_labels():
    try:
        with open(LABELS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def parse_reps(text):
    """"7+7" or "14" or 14 -> (14, [7, 7]) ; anything else -> (None, None)."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        n = int(text)
        return (n, [n]) if 0 <= n <= 200 and n == text else (None, None)
    t = str(text or '').strip().replace(' ', '')
    if not re.fullmatch(r'\d{1,3}(\+\d{1,3}){0,9}', t):
        return None, None
    runs = [int(x) for x in t.split('+')]
    return (sum(runs), runs) if sum(runs) <= 200 else (None, None)


def set_label(recording, reps, exercise=None, source='by hand'):
    """A true count for one recording (its name without .bin): the only thing anyone is asked. Returns the label."""
    n, runs = parse_reps(reps)
    if n is None:
        raise ValueError('reps must be a number such as 7 or runs such as 7+7')
    labels = load_labels()
    old = labels.get(recording, {})
    lab = dict(reps=n, runs=runs, exercise=exercise or old.get('exercise') or exercise_of(recording) or '',
               source=source, at=__import__('time').strftime('%Y-%m-%d %H:%M'))
    labels[recording] = lab
    _write_json(LABELS, labels)
    return lab


def recording_path(recording):
    p = os.path.join(RECORDINGS, recording + '.bin')
    if os.path.exists(p):
        return p
    for f in sorted(os.listdir(RECORDINGS)) if os.path.isdir(RECORDINGS) else []:
        if f.endswith('.bin') and f.startswith(recording):
            return os.path.join(RECORDINGS, f)
    return None


def file_label(path):
    """The exercise name in a recording's plan label (file version 4), or '' (a set done with no plan, older files)."""
    import struct
    try:
        data = open(path, 'rb').read()
    except OSError:
        return ''
    if len(data) < 128 or data[:4] != b'LFT1':
        return ''
    ver, hb = struct.unpack_from('<HH', data, 4)
    samples, = struct.unpack_from('<I', data, 36)
    marks, = struct.unpack_from('<I', data, 80)
    if ver < 4:
        return ''
    o = hb + samples * 12 + marks * 12 + 32
    if len(data) < o + 64 or data[o:o + 4] != b'LLB1':
        return ''
    return data[o + 24:o + 64].split(b'\0')[0].decode('utf-8', 'replace').strip()


def exercise_of(recording):
    p = recording_path(recording)
    return file_label(p) if p else ''


# ------------------------------------------------------------------ learning from labelled sets
def physics_of(r, acc):
    """The physics layer from analyze.py's own result r (its orientation and gravity) and the readings as read."""
    if r.get('cal'):
        import liftcal
        acc = liftcal.apply(acc, r['cal'])
    return physics(acc, None, r['rate'], r['U'], r['g0'], r['fall']['i'] if r.get('fall') else None)


def read_and_analyze(path, cal=None):
    import analyze
    h, rate, acc, gyr = analyze.read_bin(path)
    r = analyze.analyze(h, rate, acc, gyr, None, cal)
    return h, rate, acc, gyr, r


def v32_spans(r, P):
    st = P['step']
    return [(x['start'] / st, x['end'] / st) for x in r['reps'] if not x['partial']]


# Three workouts a week is hundreds of labelled sets a year. A learn run uses at most N_MAX of an exercise's labelled
# sets: the N_RECENT newest, then every other set whose count had to be corrected (newest first): a profile should
# follow how the person lifts now, and keep the hard cases it got wrong. The held-out check (each set counted by a
# profile learned from the others) is done for the HELD_OUT_MAX newest only. Each recording's own work (the general
# maths, the physics, the readings that give its true count) is kept in CACHE and done once per recording.
N_RECENT = int(os.environ.get('LEARN_N_RECENT', '12'))
N_MAX = int(os.environ.get('LEARN_N_MAX', '24'))
HELD_OUT_MAX = int(os.environ.get('LEARN_HELD_OUT', '6'))
CACHE = os.environ.get('LIFT_LEARN_CACHE', os.path.join(HERE, 'cache', 'learn'))


def corrected(lab):
    """A label whose count had to be corrected: the count shown then was not the true one (unknown counts as yes: an
    answer given in chat or typed in the sheet was given because the count was doubted)."""
    return lab.get('counted') is None or lab.get('counted') != lab.get('reps')


def pick_sets(mine, labels):
    """Of an exercise's labelled recordings (names sort oldest first), the ones a learn run uses."""
    newest = list(reversed(sorted(mine)))
    keep = newest[:N_RECENT]
    for r in newest[N_RECENT:]:
        if len(keep) >= N_MAX:
            break
        if corrected(labels[r]):
            keep.append(r)
    return sorted(keep)


def _cache_key(path):
    st = os.stat(path)
    me = os.path.join(HERE, 'analyze.py')
    return '%s-%d-%d-%d-%d-axis2' % (os.path.basename(path)[:-4], st.st_size, int(st.st_mtime), os.path.getsize(me),
                               os.path.getsize(os.path.abspath(__file__)))


def cached_set(path):
    """(physics P, v3.2 spans, fell) of one recording, from the cache when it is there (pickle, private)."""
    import pickle
    k = _cache_key(path)
    f = os.path.join(CACHE, k + '.pkl')
    try:
        with open(f, 'rb') as fh:
            return pickle.load(fh)
    except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ValueError):
        pass
    h, rate, acc, gyr, r = read_and_analyze(path)
    if r.get('fall'):
        out = (None, None, True)
    else:
        P = physics_of(r, acc)
        out = (P, v32_spans(r, P), False)
    try:
        os.makedirs(CACHE, mode=0o700, exist_ok=True)
        old = os.umask(0o077)
        try:
            with open(f + '.tmp', 'wb') as fh:
                pickle.dump(out, fh)
            os.replace(f + '.tmp', f)
        finally:
            os.umask(old)
        for g in os.listdir(CACHE):     # older entries of the same recording go
            if g.startswith(os.path.basename(path)[:-4] + '-') and g != k + '.pkl':
                os.remove(os.path.join(CACHE, g))
    except OSError:
        pass
    return out


def learn_exercise(name, labels=None, quiet=False):
    """Makes (or remakes) the profile of one exercise from ALL its labelled sets. Each set is read the way that gives its
    true count with the most regular cycles; every set is read the same way round (lift or lowering as the anchor,
    whichever explains the sets better in all). A set no reading explains is left out and said so; with none left, the
    old profile is kept. Returns (profile or None, lines of words)."""
    labels = labels if labels is not None else load_labels()
    mine_all = sorted(r for r, lab in labels.items() if key(lab.get('exercise')) == key(name) and lab.get('reps') is not None)
    mine = pick_sets(mine_all, labels)
    lines = []
    if len(mine) < len(mine_all):
        lines.append('%d labelled sets; this run uses %d: the %d newest and the newest of those whose count was corrected'
                     % (len(mine_all), len(mine), min(N_RECENT, len(mine_all))))
    sets = []
    for rec in mine:
        p = recording_path(rec)
        if not p:
            lines.append('%s: the recording is not on the service, left out' % rec)
            continue
        P, spans, fell = cached_set(p)
        if fell:
            lines.append('%s: the stick moved or fell during it, left out' % rec)
            continue
        sets.append(dict(rec=rec, P=P, spans=spans, N=labels[rec]['reps'], runs=labels[rec].get('runs')))
    usable = [x for x in sets if x['N'] > 0]
    if not usable:
        lines.append('no labelled set of "%s" with reps to learn from' % name)
        return load_profile(name), lines
    best = None
    for sign in (1, -1):
        got, tot, bad = [], 0.0, []
        for x in usable:
            c = choose_reading(x['P'], x['N'], x['spans'], signs=(sign,))
            if c['idx'] is None:
                bad.append((x, c['nearest']))
                continue
            got.append(dict(P=x['P'], idx=c['idx'], sign=sign, rec=x['rec'], reps=x['N'], runs=x['runs'], how=c['how'],
                            score=c['score']))
            tot += c['score']
        if got and (best is None or (len(got), tot) > (len(best[0]), best[1])):
            best = (got, tot, bad)
    if best is None:
        for x in usable:
            c = choose_reading(x['P'], x['N'], x['spans'])
            lo, hi = c.get('nearest') or (None, None)
            lines.append('%s: could not find %d repeats in this recording%s' % (
                x['rec'], x['N'], (': the nearest readings give %s' % ' and '.join(str(v) for v in (lo, hi) if v is not None))
                if (lo or hi) else ''))
        lines.append('the old profile is kept' if load_profile(name) else 'no profile made')
        return load_profile(name), lines
    got, _, bad = best
    for x, (lo, hi) in bad:
        lines.append('%s: could not find %d repeats in this recording%s; left out' % (
            x['rec'], x['N'], (': the nearest readings give %s' % ' and '.join(str(v) for v in (lo, hi) if v is not None))
            if (lo or hi) else ''))
    prof = make_profile(name, got)
    # how well it explains its own sets, and each set held out (learned from the others)
    expl = []
    newest = set(sorted(g['rec'] for g in got)[-HELD_OUT_MAX:])
    for g in got:
        n = len(count(g['P'], prof)['idx'])
        held = None
        if len(got) >= 2 and g['rec'] in newest:
            p2 = make_profile(name, [o for o in got if o is not g])
            held = len(count(g['P'], p2)['idx'])
        expl.append(dict(recording=g['rec'], reps=g['reps'], runs=g['runs'], read_as=g['how'], counted=n, held_out=held,
                         regularity=round(float(g['score']), 3)))
    prof['sets'] = expl
    prof['n_sets'] = len(got)
    prof['explains'] = sum(e['counted'] == e['reps'] for e in expl)
    held_n = sum(e['held_out'] is not None for e in expl)
    prof['held_out_right'] = sum(e['held_out'] == e['reps'] for e in expl if e['held_out'] is not None) if held_n else None
    prof['held_out_n'] = held_n
    prof['learned_at'] = __import__('time').strftime('%Y-%m-%d %H:%M')
    # in use: it counts all its own sets right, and (when it rests on two or more) at least half of them when each is
    # held out and the profile learned from the others: a profile that only remembers its own sets is not learned
    prof['use'] = prof['explains'] == len(expl) and (prof['held_out_right'] is None or
                                                      2 * prof['held_out_right'] >= held_n)
    for e in expl:
        lines.append('%s: %d reps%s, read as %s; counted by the profile %d%s' % (
            e['recording'], e['reps'], (' (%s)' % '+'.join(map(str, e['runs']))) if e['runs'] and len(e['runs']) > 1 else '',
            e['read_as'], e['counted'], '' if e['held_out'] is None else ', learned from the others %d' % e['held_out']))
    if not prof['use']:
        lines.append(('the profile does not count all of its own sets right' if prof['explains'] < len(expl) else
                      'the profile counts its own sets, but fewer than half of them when each is held out (learned from '
                      'the others)') + ': kept, NOT used for counting; the general method counts this exercise')
    save_profile(prof)
    return prof, lines


# ------------------------------------------------------------------ counting a recording with its exercise's profile
def confidence(c, prof, agree):
    """How sure the profile's count is, in plain words: from the closest call (a counted cycle that only just fits, or a
    left-out move that nearly does) and how many labelled sets the profile rests on."""
    thr = prof['fit_min']
    inn = [q for q in c['fits']]
    out = [q for d, q in c['dets'] if q < thr]
    weakest = min(inn) if inn else None
    nearest = max(out) if out else None
    gap = min([q - thr for q in inn] + [thr - q for q in out] + [1.0])
    level = 'high' if gap >= 0.15 else ('medium' if gap >= 0.05 else 'low')
    if prof.get('n_sets', 1) < 2 and level == 'high' and not agree:
        level = 'medium'
    words = '%s: learned from %d labelled set%s; the weakest counted cycle fits %s, the best left-out move %s (limit %.2f)%s' % (
        level, prof.get('n_sets', 1), '' if prof.get('n_sets', 1) == 1 else 's',
        '%.2f' % weakest if weakest is not None else '-', '%.2f' % nearest if nearest is not None else 'none',
        thr, '; the general method agrees' if agree else '; the general method counts differently')
    return level, words


def apply_profile(r, acc, prof, R=None):
    """analyze.py's result r counted again by the profile: the reps are the cycles the profile finds. Each keeps v3.2's own
    measurement of its lift where v3.2 has a lift inside that cycle (it knows floors, racks and bounces); a cycle v3.2
    did not find is measured inside the cycle alone (measure_cycle). The set's figures are worked out again as analyze.py
    does. Changes r in place and returns it."""
    import analyze
    R = R or r['rules']
    P = physics_of(r, acc)
    c = count(P, prof)
    anchors = sorted(c['idx'] + c['partial'])
    forced = {j for j, i in enumerate(anchors) if i in c['partial']}
    bounds = cycle_bounds(anchors, P, prof)
    old = list(r['reps'])
    used = set()
    reps = []
    rate = r['rate']
    for j, (a, b) in enumerate(bounds):
        best, ov = None, 0
        for k, x in enumerate(old):
            o = min(b, x['end']) - max(a, x['start'])
            if k not in used and o > ov and o >= 0.5 * (x['end'] - x['start']):
                best, ov = k, o
        if best is not None:
            used.add(best)
            x = dict(old[best])
            x['notes'] = list(x['notes'])
            x['doubts'] = list(x['doubts'])
            x['range_doubts'] = []
            x.pop('slowest', None)
            x['_forced'] = j in forced
            reps.append(x)
            continue
        m = measure_cycle(P['up_acc'], a, b, rate)
        if m is None:
            continue
        x = dict(move=None, net=m['net'], start=m['start'], end=m['end'], seconds=m['seconds'], mean=m['mean'],
                 peak=m['peak'], lowering=None, low=None, low_how=None, bottom=float(r['h'][min(m['start'], r['n'] - 1)]),
                 notes=['measured inside its cycle alone (the general method found no lift here)'], doubts=[],
                 range_doubts=[], floor=None)
        if j == 0 or j == len(bounds) - 1:
            x['doubts'].append('first or last cycle, it may hold part of the pick-up or put-down: speed doubtful')
        x['_forced'] = j in forced
        reps.append(x)
    # partial reps, the spread, runs, best and last: as analyze.py's the_set does them
    for j, x in enumerate(reps):
        others = [y['net'] for y in reps if y is not x]
        # a partial rep is what the pattern layer found to have the cycle's shape but well short of its learned range

        x['partial'] = x.get('_forced', False)
        x.pop('_forced', None)
    full = [x for x in reps if not x['partial']]
    partials = [x for x in reps if x['partial']]
    for i, x in enumerate(reps, 1):
        x['no'] = i
        if x['partial'] and not any(n.startswith('PARTIAL') for n in x['notes']):
            x['notes'].insert(0, 'PARTIAL (%.0f %% of the others)' % (100 * x['net'] / float(np.median(
                [y['net'] for y in reps if y is not x]))))
    out = dict(reps=reps, full=full, partials=partials, pickup=[], setup=[], putdown=[], runs=[], best=None, last=None,
               slowest=None, loss=None)
    if full:
        med = float(np.median([x['net'] for x in full]))
        for x in reps:
            x['off'] = x['net'] / med - 1
            if not x['partial'] and abs(x['off']) > R['SPREAD_TOL']:
                t = '%s than the others by %.0f %%' % ('shorter' if x['off'] < 0 else 'longer', 100 * abs(x['off']))
                x['range_doubts'].append(t)
        out['median'] = med
        out['spread'] = max(abs(x['off']) for x in full)
        diffs = [x['diff'] for x in full if 'diff' in x and x.get('lowering') is not None]
        out['lowering_diff'] = float(np.median(diffs)) if diffs else None
    for x in reps:
        x['speed_sure'] = not x['doubts']
        x['sure'] = x['speed_sure'] and not x['range_doubts']
    rr = analyze.runs_of([(x['start'], x['end']) for x in reps], R)
    out['runs'] = [sum(1 for i in q if not reps[i]['partial']) for q in rr] if len(rr) >= 2 else []
    for q, run in enumerate(rr):
        for i in run:
            reps[i]['run'] = q + 1
    if full:
        sure = [x for x in full if x['speed_sure']]
        best = max(sure or full, key=lambda x: x['mean'])
        slow = min(full, key=lambda x: x['mean'])
        slow['slowest'] = True
        out.update(best=best, last=full[-1], slowest=slow, loss=max(0.0, 1 - full[-1]['mean'] / best['mean']))
    # trust: the stick's own words as analyze.py says them (a fall never reaches here; a turn stays said)
    n_doubt = sum(not x['speed_sure'] for x in full)
    entered = r.get('entered') or 0
    why = []
    trust = 'good'
    last_lift = reps[-1]['end'] if reps else None
    if last_lift is not None and any(t['i'] < last_lift for t in r.get('turns', [])):
        trust = 'the stick turned on the bar'
    elif entered and reps and entered not in (len(full), len(reps)):
        trust = 'rep count doubtful'
        why.append('%d reps found%s, %d entered on the stick' % (
            len(full), (' + %d partial' % len(partials)) if partials else '', entered))
    elif full and (n_doubt >= R['SPEED_DOUBT'] * len(full) or not out['best']['speed_sure'] or
                   not out['last']['speed_sure']):
        trust = 'speeds doubtful'
        why.append('%d of %d full reps have a doubtful speed' % (n_doubt, len(full)))
    v32_n = len(r['full'])
    agree = v32_n == len(full)
    level, words = confidence(c, prof, agree)
    out.update(set_trust=trust, why=why, v32_reps=v32_n, v32_partials=len(r['partials']),
               counted_by='its profile (%s, learned from %d labelled set%s)' % (
                   prof['name'], prof.get('n_sets', 1), '' if prof.get('n_sets', 1) == 1 else 's'),
               confidence=level, confidence_words=words, profile=prof['name'],
               not_reps=[(why_, d[0][0] * P['step']) for why_, d in c['dropped']])
    r.update(out)
    return r


def general_words(r, acc, name):
    """For a set of an exercise with no usable profile: how regular the general method's reps look, as a confidence."""
    if not r['full']:
        return 'low', 'not learned yet; the general method found no reps: worth asking how many'
    P = physics_of(r, acc)
    sp = v32_spans(r, P)
    if len(sp) < 2:
        return 'low', 'not learned yet; one rep found: worth asking how many'
    j = judge(P, sorted(anchors_from_spans(P, sp)))
    level = 'medium' if j['shape'] >= 0.9 and j['worst'] >= 0.75 and j['contrast'] < 0.1 else 'low'
    return level, ('not learned yet; the reps found look %s (shapes alike %.2f, the least alike %.2f%s)%s' % (
        'regular' if level == 'medium' else 'irregular', j['shape'], j['worst'],
        ', a move left out fits as well as one counted' if j['contrast'] >= 0.1 else '',
        '' if level == 'medium' else ': worth asking how many'))


# ------------------------------------------------------------------ re-reading the sets of an exercise
def moves_text(r, P, name):
    """What the pattern layer can print about a recording with no truth: the exercise name, every move with its time,
    length, size and the pause before it, and the candidate readings (the general method's count; the most regular
    series of cycles the pattern layer finds at several sizes). Never raw readings."""
    dt = 1.0 / r['rate']
    lines = ['Exercise (as labelled): %s' % (name or 'no name'),
             'Recording: %.1f s. Moves (the bar or the stick going one way between two stops; up/down; size in inches; '
             'seconds; the pause since the previous move ended):' % (r['n'] * dt)]
    prev = None
    for k, m in enumerate(r['moves'], 1):
        pause = '' if prev is None else ', pause %.1f s' % max(0.0, (m['ms'] - prev) * dt)
        lines.append('  %2d. %5.1f-%5.1f s  %-4s %5.1f in  %.1f s%s' % (k, m['ms'] * dt, m['me'] * dt,
                                                                    'up' if m['up'] else 'down', abs(m['d']) / 0.0254,
                                                                    (m['me'] - m['ms']) * dt, pause))
        prev = m['me']
    if r.get('fall'):
        lines.append('The stick moved or fell at %.1f s: nothing after it is usable.' % (r['fall']['i'] * dt))
    lines.append('Candidate readings:')
    lines.append('  - the general maths counts %d full reps%s%s' % (
        len(r['full']), (' + %d partial' % len(r['partials'])) if r['partials'] else '',
        (' in runs %s' % '+'.join(map(str, r['runs']))) if len(r.get('runs') or []) > 1 else ''))
    if not r.get('fall'):
        best = {}
        for sign in (1, -1):
            for x in readings(P, None, sign):
                if x['count'] >= 3 and (x['count'] not in best or x['score'] > best[x['count']]['score']):
                    best[x['count']] = x
        top = max([x['score'] for x in best.values()] or [0])
        pick = sorted([x for x in best.values() if x['score'] >= top - 0.15], key=lambda x: -x['count'])[:4]
        fs = P['fs']
        for x in pick:
            if True:
                lines.append('  - %d repeated cycles from %.1f s to %.1f s (shapes alike %.2f, sizes vary %.0f %%, pace varies '
                             '%.0f %%), %d move(s) before them and %d after left out' % (
                                 x['count'], x['idx'][0] / fs, x['idx'][-1] / fs, x['shape'], 100 * x['size_cv'],
                                 100 * x['pace_cv'], len(x['lead']), len(x['tail'])))
    return '\n'.join(lines)
