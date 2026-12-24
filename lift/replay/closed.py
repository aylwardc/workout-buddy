import contextlib
import io
import json
import os
import sys

import numpy as np

from . import data as D  # noqa: F401  (puts lift/ on the path)

KEEP_HZ = 12.5       # the line kept for the page of every set's height
GAP = 3.0            # two neighbouring reps further apart than this many times the set's middle spacing are not closed
                     # as one repeat: a long pause between two runs of reps (a short pause before a last hard rep is
                     # still one repeat). It decides only where a rep's stretch ends, never whether something is a rep.
                     # (1.8 was tried first: a 4 s pause before a seventh rep of a press left that rep alone, unmeasured)

REST_SMOOTH = 0.1    # s: the acceleration along up averaged over a tenth of a second (a reading's noise is 13 mm/s^2,
                     # sample-still-65s; averaged over 0.1 s it stays under 0.01)
REST_ACC = 0.15      # m/s^2: still means within this of nothing. Gravity's size, which is taken out, reads 0.05 to 0.07
                     # m/s^2 differently as the stick faces another way (the 12-05 audit), so still can read that much
                     # off; twice that is the line. The bar rolling on the floor after a set-down (the table test) stays inside it.
REST_S = 0.9         # s: and for at least this long. The longest quiet stretch inside a move (both the general maths and
                     # the learner moving through it at 0.2 to 0.3 m/s) is 0.83 s (a press); 0.19 s inside a
                     # lowering is what broke a set of six. The table test's set-downs on the table are 0.95 to 1.75 s.
REST_BIAS = 0.10     # m/s^2: an error of the acceleration this large is still only an error of the acceleration (gravity's
                     # size reads up to 0.07 differently as the stick faces another way, the 12-05 audit); more speed left
                     # than that explains was lost in an impact. Seen: the rack test leaves 0.03 to 0.05 a second, the
                     # table test's set-downs 0.25 to 0.7.
KNOCK_END = 0.5      # s: a knock (analyze.py's: the bar met or left something) starting this close before a true rest is
                     # the bar being set down (in the table test the impact is 0.0 to 0.25 s before the quiet begins)
SET_DOWN_S = 0.3     # s: a knock followed (within KNOCK_END) by this much quiet is the bar set down for a moment. Never an
                     # anchor (shorter than a true rest); it only marks its stretch as the unsure one. (that false stop,
                     # 0.19 s, would not be one; the table test's short stops on the floor, 0.65 and 0.73 s, are)
PARTIAL_TOL = 0.30   # a rep this much shorter or longer than the middle of the reps found is not a repeat of them
                     # (analyze.py's PARTIAL: 30 % short is a partial rep); the count asked is then not shown clearly
COVER_MIN = 0.85     # a rep's mean speed is sure only if the stretch it is taken over holds this much of its travel or more
                     # (the stretch is cut where the bar is fastest; a slow start or end left out of it makes the speed

TWO_WAYS_TOL = 0.20  # a rep's travel measured two ways (cut at bottoms, cut at tops) further apart than a fifth: its
                     # speed is not sure (analyze.py's LOWER_TOL, a lift and its lowering, is the same fifth)


class Why(Exception):
    """Something the page and the sheet say in plain words."""


def _closed(x, dt):
    """One whole repeat: speed and height (from its own start) with the two closures."""
    v = np.cumsum(x - x.mean()) * dt
    v = v - v.mean()
    h = np.cumsum(v) * dt
    return v, h - h[0]


def _bridge(x, dt, v_a, v_b, dh=None):
    """A stretch that is not a repeat: from speed v_a to speed v_b; with dh, also that much net travel. The error on
    the acceleration is taken as one number (one fact) or as a number changing evenly (two facts)."""
    n = len(x)
    if n < 2:
        return np.full(n, float(v_a)), np.zeros(n)
    t = np.arange(1, n + 1) * dt
    T = n * dt
    v = v_a + np.cumsum(x) * dt
    if dh is None:
        v = v - (v[-1] - v_b) * t / T
    else:
        hr = float(v.sum() * dt)
        c0, c1 = np.linalg.solve(np.array([[T, T * T / 2], [T * T / 2, T ** 3 / 6]]), [v[-1] - v_b, hr - dh])
        v = v - (c0 * t + c1 * t * t / 2)
    return v, np.cumsum(v) * dt


def quiet(up, rate, end):
    """Per reading: the acceleration along up (averaged over REST_SMOOTH) within REST_ACC of nothing."""
    w = max(1, int(round(REST_SMOOTH * rate)))
    return np.abs(np.convolve(np.asarray(up[:end], float), np.ones(w) / w, 'same')) < REST_ACC


def true_rests(up, rate, end):
    """[(a, b)] full-rate readings where the bar is truly still (the rule above)."""
    q = quiet(up, rate, end)
    out = []
    i, n = 0, len(q)
    while i < n:
        if q[i]:
            j = i
            while j < n and q[j]:
                j += 1
            if j - i >= REST_S * rate:
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


MOVING_V = 0.08     # m/s: (lift-closed-fixes 6) a quiet stretch between two lifts of one run whose speed, worked out over
                     # the whole repeat from one lift to the next, is more than this is a slow steady lift (a grind), not

                     # twice that. A lift that slow moves 7 cm over the shortest true rest (REST_S).


def moving_quiet(up, rest, peaks, mid, dt, knocks, rate, loose=False):


    a, b = rest
    before = [p for p in peaks if p <= a]
    after = [p for p in peaks if p >= b]
    if any(a - KNOCK_END * rate <= ka <= b for ka, kb in knocks):
        return False
    if loose:
        # next to a run's first or last lift, within one repeat of it: the speed there is not known well enough to
        # test (summed from the run it misses by up to 0.8 m/s on the evidence), so in this reading it is simply not
        # taken as a rest
        if len(before) >= 2 and before[-1] - before[-2] <= GAP * mid and a - before[-1] <= mid and \
                not (after and after[0] - before[-1] <= GAP * mid):
            return True
        if len(after) >= 2 and after[1] - after[0] <= GAP * mid and after[0] - b <= mid and \
                not (before and after[0] - before[-1] <= GAP * mid):
            return True
    if not before or not after or after[0] - before[-1] > GAP * mid:
        return False
    p, q = before[-1], after[0]
    if q - p < 2:
        return False
    v = _cycle_speed(up, p, q, p, q, dt)
    return abs(float(np.mean(v[a - p:b - p]))) > MOVING_V


def lift_peaks(sig, idx, mid):
    """The fastest moment of each rep's lift (the learner's rate). The learner's anchors mark one phase of the repeat,
    not always the lift: the shift (up to three quarters of a repeat either way) at which the up speed, summed over all anchors, is
    highest is where the lifts are; each lift's own peak is then looked for a quarter repeat either side of it."""
    n = len(sig)
    reach = max(1, int(0.75 * mid))
    # three quarters of a repeat either way: the lift just before the marked phase and the one just after it are both in
    # reach (the table test marks its lowerings: the lift before each is 0.65 of a repeat back, the next one 0.48 on, and
    # the next one would take the last anchor past the end of the set, onto nothing); a neighbour's own lift, a whole
    # repeat away, is not (a lift into position before the first rep could otherwise take the first rep's place)
    best = max(range(-reach, reach + 1), key=lambda d: (sum(sig[i + d] if 0 <= i + d < n else 0.0 for i in idx), -abs(d)))
    q = max(1, int(mid // 4))
    out = []
    for i in idx:
        a, b = max(0, i + best - q), min(n, i + best + q + 1)
        out.append(a + int(np.argmax(sig[a:b])) if b > a else min(n - 1, max(0, i)))
    return out


def run_marks(sig, peaks, mid, lo, hi):
    """One run of reps (their lifts' peaks, the learner's rate): the bottom before each lift and the top after each,
    where the up speed (the learner's own signal, which cannot drift) changes sign next to the lift: going back from a
    lift's peak, the last moment it was not rising; going on from it, the first. Looked for no further than the
    neighbouring lift, or one repeat at the ends of the run (and never outside lo..hi); where the speed never changes
    sign there, its lowest point."""
    m = int(mid)

    def low_point(a, b):
        a, b = max(lo, min(a, b)), min(hi, max(a, b))
        return a + int(np.argmin(sig[a:b + 1])) if b >= a else a

    def back(p, stop):
        stop = min(max(stop, lo), p)
        i = p
        while i > stop and sig[i - 1] > 0:
            i -= 1
        return i if i > stop else low_point(stop, p)

    def on(p, stop):
        stop = max(min(stop, hi), p)
        i = p
        while i < stop and sig[i + 1] > 0:
            i += 1
        return i + 1 if i < stop else low_point(p, stop)

    bots = [back(p, q) for p, q in zip(peaks, [peaks[0] - m] + list(peaks[:-1]))]
    tops = [on(p, q) for p, q in zip(peaks, list(peaks[1:]) + [peaks[-1] + m])]
    return bots, tops


def lift_of(v, h, dt, a, pk=None):
    """The lift (the up hump) in a stretch's speed v (the stretch starting at full-rate reading a), in analyze.py's
    terms: its moving part (faster than a tenth of its peak) gives start, end, seconds and mean speed; its travel is from
    where the speed turned up to where it turned down. pk: where to look for it (index into v); else the highest."""
    if len(v) < 3:
        return None
    pk = int(np.argmax(v)) if pk is None else int(pk)
    if not v[pk] > 0:
        return None
    import learn
    thr = max(0.02, learn.MOVE_REL * float(v[pk]))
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
    return dict(start=a + la, end=a + lb, secs=secs, mean=float(v[la:lb].sum() * dt / secs), peak=float(v[pk]),
                net=float(h[min(zb, len(h) - 1)] - h[za]), bottom=a + za, top=a + zb + 1)


def _smooth_step(L):
    """0 -> 1 over L readings with no slope at either end: a height correction that leaves the speeds at both ends
    (the same as an error in the acceleration that changes evenly, as _bridge takes it)."""
    if L < 2:
        return np.ones(L), np.zeros(L)
    tau = np.arange(1, L + 1) / L
    return 3 * tau ** 2 - 2 * tau ** 3, 6 * tau * (1 - tau) / L


def _measure(up, a, b, rate):
    import learn
    sp = learn.measure_cycle(up, a, b, rate)
    if not sp:
        return None
    return dict(start=sp['start'], end=sp['end'], secs=sp['seconds'], mean=sp['mean'], peak=sp['peak'], net=sp['net'])


def _turn(up, a, b, rate):


    if b - a < int(0.2 * rate):
        return None
    dt = 1.0 / rate
    x = np.asarray(up[a:b], float)
    v = np.cumsum(x) * dt
    v = v - v[-1] * np.arange(1, len(v) + 1) / len(v)
    lf = lift_of(v, np.cumsum(v) * dt, dt, a)
    if lf is None:
        return None
    return dict(start=lf['start'], end=lf['end'], secs=lf['secs'], mean=lf['mean'], peak=lf['peak'],
                net=float(np.sum(v[v > 0]) * dt))


def _landed(knocks, a, start, rate):


    return any(a - KNOCK_END * rate <= ka <= max(a, start) for ka, kb in knocks)


def _cycle_speed(up, a, b, lo, hi, dt):
    """The speed over [lo, hi) with the correction of the whole repeat [a, b) inside or beside it: the acceleration's mean
    over the repeat taken off, the summed speed's mean over the repeat zero (learn.measure_cycle's two facts)."""
    xm = float(np.mean(up[a:b]))
    v = np.cumsum(np.asarray(up[lo:hi], float) - xm) * dt
    return v - float(np.mean(v[a - lo:b - lo]))


MARK_ITERS = 4       # placing the marks at the full rate is repeated until they stand still (two rounds, mostly)
MARK_REACH = 0.25    # s: where the speed does not change sign between a lift and its neighbours, the mark is the slowest
                     # moment no further than this from where the pattern layer put it (that layer's speed runs about
                     # 0.1 s ahead of the true one: it is summed with a slow leak, see learn.TAU_V)


def place_marks(up, bots, tops, dt, sa, sb):


    m = len(bots)
    if m < 2:
        return bots, tops
    reach = int(round(MARK_REACH / dt))
    bots, tops = list(bots), list(tops)
    for _ in range(MARK_ITERS):
        nb, nt = list(bots), list(tops)
        for k in range(m):
            p0, p1 = bots[k], max(bots[k] + 1, tops[k])         # the lift lies between the old marks
            # bottom k: inside the repeat top k-1 .. top k; the run's first, beside the repeat bottom 0 .. bottom 1
            a, b = (tops[k - 1], tops[k]) if k else (bots[0], bots[1])
            # looked for back to the top before (the run's first: up to one repeat back); where the speed does not
            # change sign that far, the slowest moment within MARK_REACH of the old mark
            lim = max(sa, tops[k - 1] if k else bots[0] - (bots[1] - bots[0]))
            near = max(lim, bots[k] - reach)
            lo, hi = min(a, lim), min(sb, max(b, p1 + 1))
            if b - a >= 2 and p1 <= hi:
                v = _cycle_speed(up, a, b, lo, hi, dt)
                pk = p0 + int(np.argmax(v[p0 - lo:p1 - lo]))
                i = pk
                while i > lim and v[i - 1 - lo] > 0:
                    i -= 1
                if i == lim and v[i - lo] > 0:
                    i = near + int(np.argmin(v[near - lo:pk - lo + 1]))
                nb[k] = i
            # top k: inside the repeat bottom k .. bottom k+1; the run's last, just after the repeat bottom m-2 .. m-1
            a, b = (bots[k], bots[k + 1]) if k + 1 < m else (bots[m - 2], bots[m - 1])
            # looked for on to the next bottom (the run's last: up to one repeat on; a slow last rep can hold a steady
            # crawl for a second or more, which the pattern layer's top does not reach)
            lim = min(sb - 1, bots[k + 1] if k + 1 < m else tops[k] + (b - a))
            near = min(lim, tops[k] + reach)
            lo, hi = max(sa, min(a, p0)), min(sb, max(b, lim + 1))
            if b - a >= 2 and lim > p1 - 1 and lo <= p0:
                v = _cycle_speed(up, a, b, lo, hi, dt)
                pk = p0 + int(np.argmax(v[p0 - lo:p1 - lo]))
                i = pk
                while i < lim and v[i + 1 - lo] > 0:
                    i += 1
                if i == lim and v[i - lo] > 0:
                    i = pk + int(np.argmin(v[pk - lo:max(pk, near) - lo + 1]))
                nt[k] = i + 1
        if nb == bots and nt == tops:
            break
        bots, tops = nb, nt
    return bots, tops


def _run_core(up, dt, sig, run_peaks, mid, st, sa, sb, rate, knocks=()):
    """A stretch [sa, sb) with two or more reps (their lifts' peaks at the learner's rate). Returns the core (first
    bottom to last top) as (a, b, v, h relative to the bottoms' level), its drawing spans, and the reps. knocks:
    analyze.py's impacts (full-rate readings), for _landed."""
    runs = [[run_peaks[0]]]
    for p, q in zip(run_peaks[:-1], run_peaks[1:]):
        if q - p <= GAP * mid:
            runs[-1].append(q)
        else:
            runs.append([q])
    lo_fs, hi_fs = sa // st, min(len(sig) - 1, max(sa // st, (sb - 1) // st))
    seg, reps = [], []
    for run in runs:
        bots, tops = run_marks(sig, run, mid, lo_fs, hi_fs)
        bots = [min(max(x * st, sa), sb) for x in bots]
        tops = [min(max(x * st, sa), sb) for x in tops]
        bots, tops = place_marks(up, bots, tops, dt, sa, sb)
        m = len(run)
        marks = [x for pair in zip(bots, tops) for x in pair]
        if any(q - p < 0.1 * rate for p, q in zip(marks[:-1], marks[1:])):
            raise Why('the bottoms and tops of the reps could not be told apart')
        if m == 1:                # a rep alone between two long pauses inside a stretch: closed on speed alone
            v, hh = _bridge(up[bots[0]:tops[0]], dt, 0.0, 0.0)
            seg.append((bots[0], tops[0], v, hh, 'rep'))
            reps.append(dict(a=bots[0], b=tops[0], ways=[], lift=lift_of(v, hh, dt, bots[0]), alone=True))
            continue
        Bc = [_closed(up[a:b], dt) for a, b in zip(bots[:-1], bots[1:])]      # holds lifts 1 .. m-1 of the run
        Tc = [_closed(up[a:b], dt) for a, b in zip(tops[:-1], tops[1:])]      # holds lifts 2 .. m
        # (lift-closed-last-rep) where the bar met or left something at each rep's bottom: looked for up to the lift's
        # strongest push (the highest acceleration along up between its bottom and its top), which ends the take-off
        landed = []
        for k in range(m):
            st_k = bots[k] + int(np.argmax(np.asarray(up[bots[k]:tops[k]], float))) if tops[k] > bots[k] else bots[k]
            landed.append(_landed(knocks, bots[k], st_k, rate))
        for k in range(m):
            ways, sp, how = [], None, None
            if k < m - 1:
                ways.append(float(np.ptp(Bc[k][1])))
                sp = _measure(up, bots[k], bots[k + 1], rate)
            if k > 0:
                ways.append(float(np.ptp(Tc[k - 1][1])))
                sp = sp or _measure(up, tops[k - 1], tops[k], rate)
            if k == 0 or k == m - 1:
                # (lift-closed-fixes 2) the run's first and last rep have one whole repeat each, so a second way: the
                # lift by itself, from the bottom to the top where the bar turns round. The last rep's repeat is the
                # lowering before it and its own lift, which match only if the depth did not change, so its speed and
                # travel are the lift's own; the first rep's repeat is its own lift and lowering, kept.
                # (lift-closed-last-rep) not where the bar met or left something at the rep's bottom (_landed): there
                # the lift by itself is not sound, and the rep is measured over its whole repeat like the reps between
                # (a bottom that is the floor is the same floor every rep). Tried against six filmed sets: the last
                # rep's error of slowed fell from up to 10 points to up to 6; the sets turning in the air unchanged.
                tw = _turn(up, bots[k], tops[k], rate)
                chk = None
                if landed[k]:
                    # kept only for the test of whether the count is shown clearly (clear): a rep that the lift by
                    # itself reads as far shorter than the others is still not taken as one of them
                    chk, tw = (float(tw['net']) if tw else None), None
                speeds = None
                if tw is not None:
                    ways.append(float(tw['net']))
                    speeds = [sp['mean'] if sp else None, tw['mean']]
                    if k == m - 1:
                        sp, how = tw, 'turn'
                # (lift-closed-last-rep) a run's first rep that starts on something (an impact at its bottom: picked
                # up from the floor or a rack) while every other rep of the run turns round in the air may start lower
                # than they do. A rep closed on itself is taken to end where it began, so it would read short and slow,
                # and nothing in the recording says by how much (summed from the rest before the set it reads the same
                # on the filmed sets): its speed is doubtful, its number kept.
                low = k == 0 and landed[0] and not any(landed[1:])
                reps.append(dict(a=bots[k], b=tops[k], ways=ways, lift=sp, alone=False, how=how, speeds=speeds,
                                 low_start=low, check=chk, landed=landed[k]))
                continue
            reps.append(dict(a=bots[k], b=tops[k], ways=ways, lift=sp, alone=False, how=how, landed=landed[k]))
        for k in range(m - 1):    # drawn: bottom to bottom, closed, one after another
            seg.append((bots[k], bots[k + 1], Bc[k][0], Bc[k][1], 'rep'))
        v, hh = Tc[-1]            # the run's last lift, out of the last top-to-top repeat
        k0 = bots[-1] - tops[-2]
        seg.append((bots[-1], tops[-1], v[k0:], hh[k0:] - hh[k0], 'rep'))
    full = []
    for k, (a, b, v, hh, kind) in enumerate(seg):
        full.append((a, b, v, hh, kind))
        if k + 1 < len(seg) and seg[k + 1][0] > b:     # a pause between two runs: back to the bottoms' level
            a2 = seg[k + 1][0]
            end_h = float(hh[-1]) if len(hh) else 0.0
            v2, h2 = _bridge(up[b:a2], dt, float(v[-1]) if len(v) else 0.0,
                             float(seg[k + 1][2][0]) if len(seg[k + 1][2]) else 0.0, -end_h)
            full.append((b, a2, v2, end_h + h2, 'pause'))
    a0, b1 = full[0][0], full[-1][1]
    V = np.zeros(b1 - a0)
    Hc = np.zeros(b1 - a0)
    spans = []
    for a, b, v, hh, kind in full:
        L = min(b - a, len(v))
        V[a - a0:a - a0 + L] = v[:L]
        Hc[a - a0:a - a0 + L] = hh[:L]
        spans.append((a, b, kind))
    return (a0, b1, V, Hc), spans, reps


def _read(path, pre=None):
    """The recording worked out by analyze.py (its orientation, gravity and offset), the learner's pattern layer, and the
    acceleration along up as analyze.py has it (with its correction of the accelerometer's offset as the stick turns),
    nothing held at zero anywhere."""
    import learn
    import liftcal
    if pre is not None:
        rate, acc, r = pre
    else:
        with contextlib.redirect_stdout(io.StringIO()):
            h, rate, acc, gyr, r = learn.read_and_analyze(path)
    P = learn.physics_of(r, acc)
    a = liftcal.apply(acc, r['cal']) if r.get('cal') else acc
    U = np.asarray(r['U'], float)
    m = min(len(U), len(a))
    up = np.einsum('ij,ij->i', np.asarray(a[:m], float), U[:m]) - r['g0'] - (U[:m] - r['u0']) @ np.asarray(r['offset'])
    return rate, r, P, up


def _stop_before(knocks, qd, sa, sb, p, rate):
    """(lift-closed-fixes 5) In the stretch [sa, sb), the last time before the reading p that the bar was set down for a
    moment: a knock (an impact) followed within KNOCK_END by at least SET_DOWN_S of quiet that ends before p. Returns
    (start, end of that quiet, the knock's start) or None."""
    best = None
    w = int(KNOCK_END * rate)
    for ka, kb in knocks:
        ka, kb = int(ka), int(kb)
        if not sa < ka < p:
            continue
        i = kb
        while i < min(kb + w, p):
            if not qd[i]:
                i += 1
                continue
            j = i
            while j < p and qd[j]:
                j += 1
            if j - i >= SET_DOWN_S * rate:
                if j < p and (best is None or i > best[0]):
                    best = (i, j, ka)
                break
            i = j
    return best


def _free(x, dt, v_a, v_b, ba, bb, stop=None):
    """A stretch closed on speed alone. The error the rests either side show (the acceleration read while truly still:
    ba, bb) is taken off first, changing evenly from one to the other. stop: the stretch ends with the bar set down (an
    impact just before the rest). The readings of an impact may not sum true (summed through one, a set-down in the table
    test reads 0.3 to 1 m/s still moving afterwards; in the rack test, 0.1 to 0.2, which an error of the acceleration
    alone explains). When more speed is left than REST_BIAS can explain, the impact lost it: the speed is summed forward
    from v_a up to the impact and is zero from there. Otherwise, and with no impact, the end speed v_b is a second fact
    and the error is spread evenly (the old way)."""
    n = len(x)
    if n < 2:
        return np.full(n, float(v_a)), np.zeros(n)
    x = np.asarray(x, float) - np.linspace(ba, bb, n)
    if stop is not None:
        stop = max(1, min(n, int(stop)))
        # was speed lost in the impact? Summed forward, the speed left at the end is more than an error of the
        # acceleration as large as the rests' own spread (REST_BIAS) could leave by the impact
        if abs(v_a + float(np.sum(x)) * dt - v_b) <= REST_BIAS * stop * dt:
            stop = None
    if stop is None:
        return _bridge(x, dt, v_a, v_b)
    v = np.zeros(n)
    v[:stop] = v_a + np.cumsum(x[:stop]) * dt
    v[stop:] = v_b
    return v, np.cumsum(v) * dt


def line(path, n, pre=None, probe=True):
    """The set's height and its reps for the count n, or dict(why=..., cause=..., nearest=[lo, hi]) in plain words.
    Never raises. pre: (rate, acc, analyze.py's result) when the caller has read and worked out the recording already.
    probe: when n is not found, look for the nearest counts that are (one more reading per count tried)."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return dict(why='no count to look for', cause='no count', nearest=[None, None])
    if n < 1 or n > 200:
        return dict(why='no count to look for', cause='no count', nearest=[None, None])
    try:
        ctx = _read(path, pre)
    except (Exception, SystemExit) as e:  # noqa: BLE001
        return dict(why='the recording could not be read (%s)' % type(e).__name__, cause='unreadable',
                    nearest=[None, None])
    o = _attempt(ctx, n)
    if not o.get('why'):
        return o
    near = [None, None]
    if probe and o.get('cause') != 'unreadable':
        for side, ks in ((0, range(n - 1, max(0, n - 4), -1)), (1, range(n + 1, n + 4))):
            for k in ks:
                if not _attempt(ctx, k).get('why'):
                    near[side] = k
                    break
    o['nearest'] = near
    o['why'] = shows_not(n, near)
    return o


def shows_not(n, near):
    """"the movement does not show 7 reps clearly; nearest that do: 6, 8" (the pages and the sheet use this)."""
    ks = [str(k) for k in near or () if k is not None]
    return 'the movement does not show %d rep%s clearly%s' % (n, '' if n == 1 else 's',
                                                               ('; nearest that do: %s' % ', '.join(ks)) if ks else '')


def clear(o, n):
    """None when the n reps found look like n repeats of one move, else the reason: a rep more than PARTIAL_TOL shorter
    or longer than the middle of the reps (analyze.py's partial rule, both ways), or measured two ways that far apart.
    Reps whose stretch had the bar set down inside it (not sure anyway) are left out of the test."""
    chk = o.get('_check') or [None] * len(o['reps'])
    tr = [(x['net'], w) for x, w in zip(o['lifts'], o['reps']) if x['net'] is not None and not w.get('set_down')]
    # (lift-closed-last-rep) a rep whose lift by itself was not used (the bar met something at its bottom) is held to
    # the same test by that reading too, as it was before
    tr2 = [t for t, w in zip(chk, o['reps']) if t is not None and not w.get('set_down')]
    if len(tr) < 2:
        return None
    mid = float(np.median([t for t, _ in tr]))
    if not mid > 0:
        return 'the reps show no travel'
    for t, w in tr + [(t, {}) for t in tr2]:
        if abs(t / mid - 1) > PARTIAL_TOL:
            return 'one rep is %.0f %% %s than the middle of them' % (100 * abs(t / mid - 1),
                                                                     'shorter' if t < mid else 'longer')
        tw = w.get('two_ways_cm')
        if tw and abs(tw[0] - tw[1]) > PARTIAL_TOL * max(1e-6, (tw[0] + tw[1]) / 2):
            return 'one rep measures %.0f and %.0f cm two ways' % (tw[0], tw[1])
    return None


def _attempt(ctx, n):
    first = None
    for loose in (False, True):
        # (lift-closed-fixes 6) a second reading, only when the first does not show the n reps clearly: a quiet stretch
        # just before a run's first lift or just after its last is not taken as a rest (a slow steady lift, a grind, is
        # as quiet as a rest; between two lifts of a run moving_quiet tells them apart, at a run's ends it cannot)
        try:
            o = _line(ctx, n, loose)
        except Why as e:
            o = dict(why=str(e), cause=str(e))
        except (Exception, SystemExit) as e:  # noqa: BLE001 (never a reason for a page or a row to fail)
            o = dict(why='the height could not be worked out (%s)' % type(e).__name__, cause=type(e).__name__)
        if not o.get('why'):
            bad = clear(o, n)
            if bad:
                o = dict(why=bad, cause=bad)
        if not o.get('why'):
            return o
        first = first or o
    # (lift-closed-last-rep) one more reading, only when neither shows the n reps clearly: a first lift straight out of
    # the stillness the recording begins with has no lowering before it, so the learner's pattern (which holds the
    # lowering before each lift) fits it worse than a put-down after the set and leaves it out. The same tests
    # (clear) judge this reading; a count that does not fit is refused as before.
    idx = _from_start(ctx, n)
    if idx is not None:
        for loose in (False, True):
            try:
                o = _line(ctx, n, loose, idx=idx)
            except Why as e:
                o = dict(why=str(e), cause=str(e))
            except (Exception, SystemExit) as e:  # noqa: BLE001
                o = dict(why='the height could not be worked out (%s)' % type(e).__name__, cause=type(e).__name__)
            if not o.get('why') and not clear(o, n):
                o['how'] = 'the learner\'s %d and a first lift straight from the start' % (n - 1)
                return o
    return first


FROM_START = 0.5     # (lift-closed-last-rep) the first lift added by _from_start: its top speed at least this share of the
                     # run's middle top speed (analyze.py's partial rule is about the same half: a rep half as big is not
                     # one of them), and it lies no further from the run's first lift than the run's widest spacing nor
                     # than its middle spacing and PARTIAL_TOL more (spaced like a rep of the run, not a lift into
                     # position with a pause after it, nor a lift from another part of the recording)


def _from_start(ctx, n):
    """(lift-closed-last-rep) Anchors for n reps: the learner's reading of n-1 and one more lift before its first, when
    the recording begins with a true rest that ends before that lift, and the lift is like the run's (FROM_START).
    Peaks at the learner's rate, or None."""
    import learn
    rate, r, P, up = ctx
    if n < 3:
        return None
    end, st, sig = min(int(P['end']), len(up)), int(P['step']), np.asarray(P['s'], float)
    rests = true_rests(up, rate, end)
    if not rests or rests[0][0] != 0:
        return None
    c = learn.choose_reading(P, n - 1, learn.v32_spans(r, P))
    if c.get('idx') is None or len(c['idx']) < 2:
        return None
    idx = sorted(int(i) for i in c['idx'])
    mid = max(float(np.median(np.diff(idx))), 0.5 * P['fs'])
    peaks = sorted(lift_peaks(sig, idx, mid))
    gaps = np.diff(peaks)
    lo = int(np.ceil(rests[0][1] / st))
    hi = peaks[0] - int(0.5 * mid)
    if hi <= lo:
        return None
    j = lo + int(np.argmax(sig[lo:hi]))
    if not lo < j < hi - 1:          # a top, not the edge of the stretch looked in
        return None
    if sig[j] < FROM_START * float(np.median(sig[peaks])) or peaks[0] - j > min(float(gaps.max()), (1 + PARTIAL_TOL) * float(np.median(gaps))):
        return None
    return [j] + peaks


def _line(ctx, n, loose=False, idx=None):
    import learn
    rate, r, P, up = ctx
    end, dt, st, sig = min(int(P['end']), len(up)), 1.0 / rate, int(P['step']), P['s']
    if end < 2 * rate:
        raise Why('the recording is too short')
    if idx is not None:
        c = dict(idx=list(idx), how='given')
    else:
        c = learn.choose_reading(P, n, learn.v32_spans(r, P))
    if c.get('idx') is None:
        raise Why('no reading of the movement gives %d repeats' % n)
    idx = sorted(int(i) for i in c['idx'])
    mid = float(np.median(np.diff(idx))) if len(idx) >= 2 else float(P.get('period') or 2.5) * P['fs']
    mid = max(mid, 0.5 * P['fs'])
    peaks = sorted(lift_peaks(sig, idx, mid))
    def split(rests):
        """The stretches between true rests (the start and end of the recording count as still): (stretches, edges,
        owner of each peak, the rest index after each stretch or None)."""
        cuts = [(0, 0)] + rests + [(end, end)]
        bias = [float(np.mean(up[a:b])) if b > a else None for a, b in cuts]
        stretches, edges, after = [], [], []
        for j in range(len(cuts) - 1):
            (a, b), (a2, b2) = cuts[j], cuts[j + 1]
            if a2 - b < 0.1 * rate:
                continue
            ba, bb = bias[j], bias[j + 1]
            ba = bb if ba is None else ba
            bb = ba if bb is None else bb
            stretches.append((b, a2))
            after.append(j if j < len(rests) else None)
            # the bar set down just before the rest that ends this stretch: the last knock starting within KNOCK_END
            kn = [(ka, kb) for ka, kb in r.get('knocks') or [] if b < ka < a2]
            k_end = [ka for ka, kb in kn if a2 - ka <= KNOCK_END * rate and b2 > a2]
            # the bar set down inside the stretch (a knock with the bar quiet just after it), for less than a true rest:
            # NOT an anchor; but the speed the impact lost is not known (see _free), so this stretch is the unsure one
            inner = any(ka not in k_end and qd[min(end, kb):min(end, kb + int(KNOCK_END * rate))].sum() >= SET_DOWN_S * rate
                        for ka, kb in kn)
            edges.append((ba or 0.0, bb or 0.0, (max(k_end) - b) if k_end else None, inner))
        owner = []
        for p in peaks:
            q = min(end - 1, p * st)
            owner.append(min(range(len(stretches)), key=lambda j: 0 if stretches[j][0] <= q < stretches[j][1] else
                             1 + min(abs(q - stretches[j][0]), abs(q - stretches[j][1]))) if stretches else 0)
        return stretches, edges, owner, after

    def single_move(j, stretches, edges):
        """A stretch with one rep in it that is ONE move (the bar ends most of the way to where it went: a lift onto a
        table), not a rep that goes down and up again between two rests."""
        sa, sb = stretches[j]
        ba, bb, stop, inner = edges[j]
        hh = _free(up[sa:sb], dt, 0.0, 0.0, ba, bb, stop)[1]
        return len(hh) > 1 and abs(float(hh[-1])) >= 0.5 * float(np.ptp(hh))

    # A rest inside a run of reps (a pause held still at the top, a second standing between two reps) is not a place to
    # cut the run: the reps either side of it are still repeats and are closed as such. The rest is dropped there when
    # the reps either side of it belong to one run (no further apart than GAP repeats), or when one side is a run and
    # the other a single rep that is not one move, or both are such single reps. Rests next to a single move (a lift
    # onto a table) are kept.
    rests = [x for x in true_rests(up, rate, end) if not moving_quiet(up, x, [q * st for q in peaks], mid * st, dt,
                                                                     r.get('knocks') or [], rate, loose)]
    qd = quiet(up, rate, end)
    for _ in range(len(rests) + 1):
        stretches, edges, owner, after = split(rests)
        cnt = [owner.count(j) for j in range(len(stretches))]
        drop = None
        for j in range(len(stretches) - 1):
            if after[j] is None or cnt[j] == 0 or cnt[j + 1] == 0:
                continue
            pa = max(peaks[i] for i in range(len(peaks)) if owner[i] == j)
            pb = min(peaks[i] for i in range(len(peaks)) if owner[i] == j + 1)
            if (cnt[j] >= 2 and cnt[j + 1] >= 2 and pb - pa <= GAP * mid) or \
                    (cnt[j] >= 2 and cnt[j + 1] == 1 and not single_move(j + 1, stretches, edges)) or \
                    (cnt[j] == 1 and cnt[j + 1] >= 2 and not single_move(j, stretches, edges)) or \
                    (cnt[j] == 1 and cnt[j + 1] == 1 and pb - pa <= GAP * mid and not single_move(j, stretches, edges)
                     and not single_move(j + 1, stretches, edges)):
                drop = after[j]
                break
        if drop is None:
            break
        rests = rests[:drop] + rests[drop + 1:]
    if not stretches:
        raise Why('the bar never moved')
    # each stretch: free parts (closed on speed alone, height free) and fixed ones (reps closed on themselves)
    parts = []          # dict(a, b, v, h (from 0 at a), free, kind)
    reps = []
    for j, (sa, sb) in enumerate(stretches):
        mine = [peaks[i] for i in range(len(peaks)) if owner[i] == j]
        first, last = j == 0, j == len(stretches) - 1
        ba, bb, stop, inner = edges[j]
        if len(mine) <= 1:
            frm = 'the rests either side'
            sd = _stop_before(r.get('knocks') or [], qd, sa, sb, min(sb - 1, max(sa, mine[0] * st)), rate) if mine else None
            if sd is not None:
                # (lift-closed-fixes 5) a lift that is not in a run and starts from the bar set down for a moment (an
                # impact, then at least SET_DOWN_S still) is summed from that stop, where the speed is zero: a much
                # shorter sum than from the true rest before it, through the lowering and the impact. The stretch before
                # the stop ends at zero speed, set down (its impact's lost speed handled as for a set-down at a rest).
                qa, qb, ka = sd
                v0, h0 = _free(up[sa:qa], dt, 0.0, 0.0, ba, float(np.mean(up[qa:qb])), ka - sa)
                parts.append(dict(a=sa, b=qa, v=v0, h=h0, free=True, inner=False, kind='setup' if first else 'move'))
                sa, ba, inner, frm = qb, float(np.mean(up[qa:qb])), False, 'a short stop'
                stop = None if edges[j][2] is None else (stretches[j][0] + edges[j][2]) - sa
                if stop is not None and stop <= 0:
                    stop = None
            v, hh = _free(up[sa:sb], dt, 0.0, 0.0, ba, bb, stop)
            parts.append(dict(a=sa, b=sb, v=v, h=hh, free=True, inner=inner, kind='setup' if first and not mine else
                              'putdown' if last and not mine else 'move'))
            if mine:
                p = min(sb - 1, max(sa, mine[0] * st))
                w = max(1, int(0.25 * mid * st))
                lo_, hi_ = max(sa, p - w), min(sb, p + w + 1)
                pk = lo_ - sa + int(np.argmax(v[lo_ - sa:hi_ - sa]))
                lf = lift_of(v, hh, dt, sa, pk)
                if lf is None:
                    raise Why('a rep shows no lift')
                parts[-1]['lift_span'] = (lf['bottom'], lf['top'])
                reps.append(dict(a=lf['bottom'], b=lf['top'], ways=[], lift=lf, alone=False, single=True, rest_at=sb,
                                 inner=inner, span=(sa, sb), pk=sa + pk, frm=frm))
            continue
        (a0, b1, Vc, Hc), spans, rr = _run_core(up, dt, sig, mine, mid, st, sa, sb, rate,
                                                [(int(ka), int(kb)) for ka, kb in r.get('knocks') or []])
        reps += rr
        vs, hs = _free(up[sa:a0], dt, 0.0, float(Vc[0]) if len(Vc) else 0.0, ba, ba)
        parts.append(dict(a=sa, b=a0, v=vs, h=hs, free=True, inner=inner, kind='setup' if first else 'move'))
        parts.append(dict(a=a0, b=b1, v=Vc, h=Hc, free=False, kind='core', spans=spans))
        vp, hp = _free(up[b1:sb], dt, float(Vc[-1]) if len(Vc) else 0.0, 0.0, bb, bb,
                       None if stop is None or sa + stop <= b1 else sa + stop - b1)
        parts.append(dict(a=b1, b=sb, v=vp, h=hp, free=True, inner=inner, kind='putdown' if last else 'move'))
    if len(reps) != n:
        raise Why('%d reps were looked for and %d found' % (n, len(reps)))
    parts = [p for p in parts if p['b'] > p['a']]
    # chained: each part starts at the height the one before it ended (a rest holds it); then the set is taken to end
    # where it began, the difference shared among the free parts by the fourth power of their length
    deltas = [float(p['h'][-1]) if len(p['h']) else 0.0 for p in parts]
    mis = float(sum(deltas))
    # which free parts take it, first that has any: those with a set-down inside (their speed is not known from there),
    # then those with no rep in them (a set-up, a put-down, a move between rests), last a single lift's own stretch
    def klass(p):
        return 0 if p.get('inner') else 2 if 'lift_span' in p else 1
    take = min([klass(p) for p in parts if p['free']], default=None)
    wts = [((p['b'] - p['a']) * dt) ** 4 if p['free'] and klass(p) == take else 0.0 for p in parts]
    W = sum(wts)
    corr = [(-mis * w / W) if W > 0 else 0.0 for w in wts]
    H = np.zeros(end)
    V = np.zeros(end)
    level = 0.0
    k = 0
    for p, d, cc in zip(parts, deltas, corr):
        if p['a'] > k:
            H[k:p['a']] = level        # a rest: still, at the height reached
        L = p['b'] - p['a']
        hh = np.asarray(p['h'][:L], float)
        vv = np.asarray(p['v'][:L], float)
        if cc:
            s, ds = _smooth_step(len(hh))
            hh = hh + cc * s
            vv = vv + cc * ds / dt
        H[p['a']:p['a'] + len(hh)] = level + hh
        V[p['a']:p['a'] + len(vv)] = vv
        level += d + cc
        k = p['b']
    if k < end:
        H[k:end] = level
    # the reps in time order; their lifts in analyze.py's shape. A single lift between two rests is measured on the
    # final line (its share of the tie-up included); a rep in a run by its own closure.
    reps.sort(key=lambda x: x['a'])
    lifts = []
    for no, x in enumerate(reps, 1):
        lf = x['lift']
        if x.get('single'):
            # a lift between two rests. Its travel is from its bottom to its top; but a lift that ends set down on
            # something (the rest after it is more than half way up it) is measured to that rest: a bar lifted onto a
            # table goes a little higher to clear the edge and is set down, and the table's height is the rest's
            # (lift-closed-fixes 5) its speed and its travel from one line: the final one, tie included
            sa_, sb_ = x['span']
            lf2 = lift_of(V[sa_:sb_], H[sa_:sb_] - H[sa_], dt, sa_, x['pk'] - sa_)
            if lf2 is not None:
                lf = lf2
                x['a'], x['b'] = lf['bottom'], lf['top']
            top_ = float(H[min(end - 1, x['b'] - 1)] - H[x['a']])
            rest_ = float(H[min(end - 1, x['rest_at'])] - H[x['a']])
            # a lift summed from a short stop ends at its own top: the rest after it follows an impact, whose lost speed
            # makes the height of that rest the less sure of the two
            ww = [rest_ if rest_ > 0.5 * top_ and x.get('frm') != 'a short stop' else top_]
            lf = dict(lf, net=ww[0])
            x['ways'] = ww
        ways = x['ways']
        travel = float(np.mean(ways)) if ways else (float(lf['net']) if lf else None)
        if x.get('how') == 'turn' and lf is not None:
            travel = float(lf['net'])       # the last rep of a run: travel and speed from its own lift (one line)
        sp2 = [s for s in (x.get('speeds') or ()) if s is not None]
        sure = lf is not None and not x.get('alone') and not x.get('inner') and not x.get('low_start') and (
            len(ways) < 2 or abs(ways[0] - ways[1]) <= TWO_WAYS_TOL * max(
            1e-6, float(np.mean(ways)))) and (len(sp2) < 2 or abs(sp2[0] - sp2[1]) <= TWO_WAYS_TOL * max(1e-6, float(np.mean(sp2))))
        # (lift-closed-fixes 2) its speed and its travel from one stretch: the speed's window holds nearly all the travel
        if sure and travel and travel > 0 and lf.get('mean') is not None and lf.get('secs'):
            sure = float(lf['mean']) * float(lf['secs']) >= COVER_MIN * travel

        # them is about the stretch the rep was measured over, and which only about the lift's own window. Nothing new
        # is tested and `sure` is unchanged.
        x['doubt'] = [w for w, bad in (
            ('no lift', lf is None), ('alone', bool(x.get('alone'))), ('set down', bool(x.get('inner'))),
            ('low start', bool(x.get('low_start'))),
            ('two ways', len(ways) >= 2 and abs(ways[0] - ways[1]) > TWO_WAYS_TOL * max(1e-6, float(np.mean(ways)))),
            ('two speeds', len(sp2) >= 2 and abs(sp2[0] - sp2[1]) > TWO_WAYS_TOL * max(1e-6, float(np.mean(sp2)))))
            if bad]
        if lf is not None and not x['doubt'] and not sure:
            x['doubt'].append('cover')
        if lf is None:
            lifts.append(dict(no=no, start=int(x['a']), end=int(x['b']), secs=None, mean=None, peak=None,
                              net=None if travel is None else round(travel, 6), partial=False, speed_sure=False))
            continue
        lifts.append(dict(no=no, start=int(lf['start']), end=int(lf['end']), secs=round(float(lf['secs']), 5),
                          mean=round(float(lf['mean']), 6), peak=round(float(lf['peak']), 6),
                          net=None if travel is None else round(travel, 6), partial=False, speed_sure=bool(sure)))
    # what is drawn solid (the reps) and dashed (the rest)
    draw = []
    for p in parts:
        if p['kind'] == 'core':
            draw += [(a, b, w) for a, b, w in p['spans']]
        elif 'lift_span' in p:
            a_, b_ = p['lift_span']
            draw += [(p['a'], a_, 'move'), (a_, b_, 'rep'), (b_, p['b'], 'move')]
        else:
            draw.append((p['a'], p['b'], p['kind']))
    draw = [(a, b, w) for a, b, w in draw if b > a]
    kk = max(1, int(round(rate / KEEP_HZ)))
    out = dict(n=int(n), how=c.get('how'), fs=round(rate / kk, 4), cm=[round(100 * float(x), 1) for x in H[::kk]],
               parts=[[round(a * dt, 2), round(b * dt, 2), w] for a, b, w in draw],
               rests=[[round(a * dt, 2), round(b * dt, 2)] for a, b in rests],
               reps=[dict(t0=round(x['a'] * dt, 2), t1=round(x['b'] * dt, 2),
                          travel_cm=None if lf['net'] is None else round(100 * lf['net'], 1),
                          two_ways_cm=[round(100 * w, 1) for w in x['ways']] if len(x['ways']) == 2 else None,
                          mean=None if lf['mean'] is None else round(lf['mean'], 3),
                          peak=None if lf['peak'] is None else round(lf['peak'], 3),
                          between_rests=bool(x.get('single')), set_down=bool(x.get('inner')),
                          measured_from=x.get('frm') or ('its own lift' if x.get('how') == 'turn' else 'whole repeats'),
                          doubt=list(x.get('doubt') or []),

                          # only looked for in a run of reps): the lowering that ends there ends in an impact
                          landed=bool(x.get('landed')))
                     for x, lf in zip(reps, lifts)],
               lifts=lifts, misclosure_cm=round(100 * mis, 1), rate=float(rate),
               _check=[x.get('check') for x in reps])
    full = [x for x in lifts if x['mean'] is not None]
    if full:
        # (lift-closed-fixes 3) the best is the fastest full rep of all, doubtful or not: a rep is never "slower than the
        # best" by less than nothing, and slowed does not hang on the doubt flags. Whether the best or the last rep is
        # doubtful is said beside them (best_sure, last_sure) for the Note.
        best = max(full, key=lambda x: x['mean'])
        lastr = full[-1]
        out.update(best=best['mean'], best_no=best['no'], last=lastr['mean'], last_no=lastr['no'],
                   best_sure=bool(best['speed_sure']), last_sure=bool(lastr['speed_sure']),
                   loss=max(0.0, 1 - lastr['mean'] / best['mean']) if best['mean'] else None)
    out['_h'] = H
    out['_v'] = V
    out['_parts'] = draw
    return out


def public(o):
    """What goes into a file: no arrays."""
    return {k: v for k, v in o.items() if not k.startswith('_')}


def write(path, out_dir, n, o=None):
    """<out_dir>/<recording>.closed.json (mode 600) for the count n (o: line()'s result, if worked out already)."""
    rec = os.path.splitext(os.path.basename(path))[0]
    if o is None:
        o = line(path, n)
    o = public(o)
    out = os.path.join(out_dir, rec + '.closed.json')
    tmp = out + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            json.dump(o, f, separators=(',', ':'))
        os.chmod(tmp, 0o600)
        os.replace(tmp, out)
    finally:
        os.umask(old)
    return o


def one(path, n, exercise=None, cal=False):
    """For sheet.py: the maths' own result (export_expected.py --one's shape) and this one for the count n (None: the
    maths' own count). The recording is read and worked out once for both."""
    import analyze
    import export_expected as E
    import liftcal
    calib = liftcal.load(os.path.join(D.LIFT, 'calibration.json')) if cal else None
    with contextlib.redirect_stdout(io.StringIO()):
        h, rate, acc, gyr = analyze.read_bin(path)
        r = analyze.analyze(h, rate, acc, gyr, None, calib, exercise or None)
    res = E.result(r)
    if n is None:
        n = res['reps']
    c = line(path, n, pre=(rate, acc, r)) if n else dict(why='no count to look for')
    return dict(maths=res, closed=public(c))


def _cli(argv):
    if '--one' in argv:
        i = argv.index('--one')
        path = argv[i + 1]
        n = argv[i + 2] if len(argv) > i + 2 and not argv[i + 2].startswith('--') else None
        ex = argv[argv.index('--exercise') + 1] or None if '--exercise' in argv else None
        if '--exercise' not in argv and '--no-profile' not in argv:
            import learn
            ex = learn.file_label(path) or None
        print(json.dumps(one(path, int(n) if n not in (None, '') else None, ex, '--cal' in argv)))
        return 0
    import learn
    if not argv:
        print(__doc__)
        return 2
    out_dir = argv[0]
    labels = json.load(open(learn.LABELS))
    for rec in sorted(labels):
        p = os.path.join(learn.RECORDINGS, rec + '.bin')
        if not os.path.isfile(p) or not (os.path.isfile(os.path.join(out_dir, rec + '.html')) or '--all' in argv):
            continue
        o = write(p, out_dir, labels[rec]['reps'])
        tr = [x['travel_cm'] for x in o.get('reps', []) if x['travel_cm'] is not None]
        print(rec[:3], 'said %2d' % labels[rec]['reps'],
              ('travel %5.1f to %5.1f cm, end %+.0f cm before tying' % (min(tr), max(tr), o['misclosure_cm']))
              if tr else o.get('why'))
    return 0


if __name__ == '__main__':
    sys.exit(_cli(sys.argv[1:]))
