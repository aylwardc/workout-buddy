#!/usr/bin/env python3


import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import analyze_v2 as V2  # noqa: E402
import liftcal  # noqa: E402

read_bin = V2.read_bin
spans = V2.spans
IN = 0.0254
DEBUG = False
ACC_OFFSET = (0.0, 0.0, 0.0)

# The rules. Each is a property of how a bar, a lifter or the stick behaves, not fitted to one recording;
# test_real.py --sensitivity shows how the results move when each is changed by a third either way.
RULES = dict(V2.RULES)   # v2's: JERK, KNOCK_GROUP, WINDOW, ACC_TOL, GYRO_TOL, GYRO_WOBBLE, RING, MIN_REST, SPEED_GATE,
                         # SURE_REST, HOVER, TAU, CAL_GYRO, REP_MIN_M, REP_REL (see analyze_v2.py)
RULES.update(
    WIN0=4.0,          # s: drift window before the reps' own cycle is known: two cycles of a brisk rep (1 s each way)
    WIN_REL=1.0,       # the window as a share of the measured cycle (down and up): one cycle averages a repeating speed to zero
    WIN_MIN=1.5,       # s: no rep cycle is shorter
    WIN_MAX=15.0,      # s: nor longer (a 6 s grind each way is 12 s)
    TURN_V=0.03,       # m/s: a turn-around needs the speed this far either side of zero (the filtered speed's noise is about 0.01)
    MERGE_M=0.04,      # m: a move smaller than this (1.6 in) between two stops is a wobble
    SIZE_TOL=0.33,     # a rep is within a third of the set's middle move: between one lifter repeating a rep (within 10 %)

    LOWER_TOL=0.20,    # a lift and the lowering beside it may differ by a fifth: the lifter's own top and bottom vary by an
                       # inch or two (5-10 %) and each move's own error is about 5 %; more means the measurement is off
    SPREAD_TOL=0.15,   # a lift more than this from the set's median is marked (shorter or longer than the others)
    FALL_ACC=1.0,      # m/s^2: a stick falling freely reads under this; on a bar in the hands it never does (rows reach 1.5)
    FALL_T=0.10,       # s: ... for this long (5 cm of free fall)
    SPIN=20.0,         # rad/s averaged over 0.1 s: 3 turns a second; a bar in the hands rolls far slower (15 at most seen)
    BELOW_M=0.15,      # m: a bar on plates cannot go lower than the floor it started on; more than this is error
    ABOVE_M=2.6,       # m: nor higher than a tall lifter's arms overhead
    ADJ=0.30,          # s: a knock this close to a rest is the bar leaving or being set down there (part of the move, as v2)
    OFFSET_PULL=1.0,   # how strongly the accelerometer offset is held to ACC_OFFSET against a recording's own still rests
    REST_V=0.05,       # m/s: a pause in the hands is a stop only where the speed is under this (a 6 s rep moves at 0.09 on average)
    REST_REL=0.10,     # ... or under this share of the piece's fast speed (its 95th percentile): a summed speed is off by
                       # a few hundredths of a m/s after a hand-held pause, which matters only next to slow moves
    STILL_GYR=0.03,    # rad/s averaged: dead still (the bar on the floor or a rack); hands are never this still
    TOUCH_REL=2.0,     # a stretch between rests shorter than this many cycles is corrected from its two rests (v2); only in
                       # longer ones is a knock taken as a touch (the bar stopped on the floor)
    STICK_TURN=60.0,   # degrees the stick's "up" turns in half a second, at a floor touch (see ROLL_RATE)

    PICK_GO=0.25,      # m/s: the pick-up has begun once the speed summed from the floor rest passes this (a quarter of a
                       # brisk lift's peak; the drift of a few seconds standing still stays well under it)
    STOP_REL=0.10,     # the pick-up has stopped (at the shoulders, at the hips) where its speed falls under this share of its
                       # peak: a clean's double pull dips to 60 % of its peak and goes on; a stop is far lower than that
    CLOSE_MAX=4.0,     # s: a floor-to-floor closure over longer than this makes the lift's speed doubtful: it assumes the
                       # accelerometer's own drift is negligible, and at 0.03 m/s^2 (the most seen in a rest) 4 s puts 0.06 m/s

    V0_TOL=0.05,       # m/s: a closure that says the bar left the floor going DOWN by more than this was not taken between two
                       # floor contacts (from a dead rest the closure gives +0.03 to +0.04, the size of its own error)
    V0_MAX=1.5,
                       # speed is taken where the touch's ringing has died (0.1 to 0.25 s after it), so it holds the bounce
                       # (at most the arrival speed, 0.2 to 0.9 m/s seen) and what the lifter's pull has added by then
    MOVE_REL=0.10,     # a lift's mean speed is taken over the part faster than this share of its peak (v3: over 0.02 m/s):
                       # its slow first and last moments carry little distance but much time, and a speed error of a few
                       # hundredths of a m/s (drift, a bounce read slightly wrong) moves where they start and end most
    PARTIAL=0.30,      # a lift this much shorter than the middle of the others is a partial rep: full reps in the eight

                       # 5 %; a third less is well outside both
    ROLL_RATE=8.0,     # rad/s averaged over 0.1 s: a bar rolling on the floor this fast would travel 1.8 m/s on 45 cm plates
                       # (1.2 m/s on 30 cm ones); the stick swinging round the bar on its magnet reached 15 to 19
    HOLD=0.10,         # s: a lift whose speed reading stays flat this long near the top is being held there (a lockout)
    HOLD_MAX=0.60,     # s: from a tenth of its peak, a lift reaches its top within this (a 6 s grind slows over about 0.5)
    IMPACT=10.0,       # m/s^2 above gravity: a knock during a lift this hard is an impact (the bar meeting something; the
                       # stick rattles on its magnet and the sum across it goes wrong, as v2 found); lifting itself, rattling

    REFIND_T=0.10,     # s: "up" is found again from gravity over a quiet stretch this long after a turn (half a wobble of the

    TURN_NEAR=0.5,     # s: a turn starting this soon after a knock (or in a rest) is "at a floor touch"
    SPEED_DOUBT=0.34,  # a set's speeds are doubtful when this share of its full reps (a third) has a doubtful speed

    CLOSE_RACK_M=0.30, # m: a set from a rack is closed onto the height it started from only when it misses it by up to this

                       # else (dropped to the floor: half a metre or more), and the stretch is left as it was
    RUN_GAP=3.0,       # a pause between two lifts more than this many times the set's middle one ends a run ("several times


    LEAD_REL=2.0,      # the series begins with the first run holding more than twice as many lifts as all before it: getting
                       # into position takes one lift, perhaps two; a cluster set's runs are of about the same size
    LEAVE_DV=0.10,     # m/s: which way the bar leaves a quiet stretch: the first way its summed speed moves this far (twice the
                       # REST_V of a stop; a lift off the floor passes it in 0.13 s, a press slowing into its lockout in 0.12 to
                       # 0.3 s, and the sum's own error over a second is under half of it)
    LEAVE_T=1.0,       # s: ... looked for this long after it (a bar picked up again goes within half a second)
    STOP_DV=0.10,      # m/s: a bar set down after a knock gains no speed between the knock and the quiet stretch (under 0.06 in


    # switches, not thresholds (left out of the sensitivity table)
    EDGE=1, KNOCK_FIT=0, MEASURE=0, ITER=0, KNOT_REL=2.0, BIAS_SIGMA=0.05, TURN_SIGMA=0.03, DRIFT_STIFF=10.0,
    CLIP_FRAC=0.98, FLOOR=1, PICKSTOP=1, GAP=1, REFIND=1, LEAVE=1, RACK=1, LOO=1, CLOSE_RACK=1, TOP_END=1, SETUP=1,
)
SWITCHES = ('EDGE', 'KNOCK_FIT', 'MEASURE', 'ITER', 'KNOT_REL', 'BIAS_SIGMA', 'TURN_SIGMA', 'DRIFT_STIFF', 'CLIP_FRAC',
            'FLOOR', 'PICKSTOP', 'SPEED_DOUBT', 'GAP', 'REFIND', 'LEAVE', 'RACK', 'LOO', 'CLOSE_RACK', 'TOP_END', 'SETUP')


def box2(x, k, start_zero, end_kind):
    k = max(3, int(k) | 1)
    n = len(x)
    p = min(k, n - 1)
    head = -x[1:p + 1][::-1] if start_zero else x[1:p + 1][::-1]
    if end_kind == 'zero':
        tail = 2 * x[-1] - x[-p - 1:-1][::-1]
    else:
        tail = x[-p - 1:-1][::-1]
    y = np.r_[head, x, tail]
    c = np.ones(k) / k
    m = np.convolve(np.convolve(y, c, 'same'), c, 'same')
    return m[p:p + n]


def turnarounds(vh, band):
    out = []
    state = 0
    last_out = None
    for i, x in enumerate(vh):
        if x > band or x < -band:
            s = 1 if x > 0 else -1
            if state and s != state:
                out.append((last_out + i) // 2)
            state = s
            last_out = i
    return out


def find_fall(acc, gyr, rate, R):
    am = np.linalg.norm(V2.smooth(acc, max(3, int(0.05 * rate))), axis=1)
    gs = np.linalg.norm(V2.smooth(gyr, max(3, int(0.1 * rate))), axis=1)
    found = []
    for s, e in spans(am < R['FALL_ACC']):
        if (e - s) / rate >= R['FALL_T']:
            found.append((s, 'free fall for %.2f s' % ((e - s) / rate)))
            break
    for s, e in spans(gs > R['SPIN']):
        if (e - s) / rate >= 0.1:
            found.append((s, 'spinning at up to %.0f rad/s for %.2f s' % (gs[s:e].max(), (e - s) / rate)))
            break
    if not found:
        return None
    found.sort()
    return dict(i=int(found[0][0]), why='; '.join(w for _, w in found))


def knock_columns(jerk, p0, p1, knocks, R):
    """For the knocks inside [p0, p1) (a lift-off or a set-down next to a rest, or a rattle): one column, 0
    before the first, rising across each in proportion to jerk squared, 1 after the last: as v2, whatever
    the sum got wrong across the knocks is put there, shared by how violent each was."""
    if not knocks:
        return []
    w = np.zeros(p1 - p0)
    for a, b in knocks:
        w[a - p0:b - p0] = jerk[a:b] ** 2 + 1e-9
    return [np.cumsum(w) / w.sum()]


def drift_fit(V0, obs, end_zero, cols, K, R, dt_):
    """The slow drift d of the summed speed V0 over one piece: d is 0 at the piece's start (the speed is known
    there), piecewise straight between knots K readings apart, plus a step at each knock inside. Fitted so that
    V0 - d is zero at the turn-arounds `obs` (and at the end when end_zero), bending only as much as they ask:
    a weak pull toward no drift at all (DRIFT_PULL) and a stronger one toward a straight line (DRIFT_STIFF)."""
    n = len(V0)
    knots = list(range(0, n - 1, max(1, K)))
    if knots[-1] != n - 1:
        if n - 1 - knots[-1] < K // 3 and len(knots) > 1:
            knots[-1] = n - 1
        else:
            knots.append(n - 1)
    m = len(knots) - 1                       # free knot values (knot 0 is fixed at 0)
    i = np.arange(n)
    B = np.zeros((n, m))
    for j in range(1, m + 1):
        a, c = knots[j - 1], knots[j]
        up = (i >= a) & (i <= c)
        B[up, j - 1] = (i[up] - a) / max(1, c - a)
        if j < m:
            e = knots[j + 1]
            dn = (i > c) & (i <= e)
            B[dn, j - 1] = (e - i[dn]) / max(1, e - c)
    X = np.c_[B, np.array(cols).T] if cols else B
    p = X.shape[1]
    rows, ys = [], []
    for o in obs:
        rows.append(X[o]); ys.append(V0[o])
    if end_zero:
        rows.append(30 * X[n - 1]); ys.append(30 * V0[n - 1])
    D1 = np.zeros((m, p))
    for j in range(m):
        # the drift may change between two knots by about BIAS_SIGMA times the time between them; a speed
        # at a stop is known to about TURN_SIGMA: the pull is the ratio of the two, squared
        w = R['TURN_SIGMA'] / (R['BIAS_SIGMA'] * max(dt_, (knots[j + 1] - knots[j]) * dt_))
        D1[j, j] = w
        if j:
            D1[j, j - 1] = -w
    D2 = np.zeros((max(0, m - 1), p))
    for j in range(m - 1):
        D2[j, j + 1], D2[j, j] = 1, -2
        if j:
            D2[j, j - 1] = 1
    reg = [D1, math.sqrt(R['DRIFT_STIFF']) * D2]
    if cols:
        Kr = np.zeros((len(cols), p))
        Kr[:, m:] = np.eye(len(cols)) * 1e-3
        reg.append(Kr)
    rows = np.array(rows).reshape(-1, p)
    ys = np.array(ys)
    wt = np.ones(len(ys))
    regA = np.vstack(reg)
    for _ in range(4):
        # a stop put in the wrong place (in the middle of a move) would drag the whole drift: stops whose
        # speed the fit cannot bring near zero count less and less (a Cauchy weight, scale 3 x TURN_SIGMA)
        A_ = np.vstack([rows * wt[:, None], regA])
        y = np.r_[ys * wt, np.zeros(regA.shape[0])]
        coef = np.linalg.lstsq(A_, y, rcond=None)[0]
        res = ys - rows @ coef
        new = 1.0 / np.sqrt(1.0 + (res / (3 * R['TURN_SIGMA'] * np.where(np.arange(len(ys)) < len(obs), 1, 30))) ** 2)
        if np.allclose(new, wt, atol=0.01):
            break
        wt = new
    return X @ coef, coef[m:]


def wobbles(stops, v, n, dt, R):
    """Drop stops that bound a wobble: a move under MERGE_M. Both stops go when the wobble sits between two
    moves the same way (a dip inside one move), else the one that joins it to the move going its own way."""
    stops = list(stops)
    while stops:
        edges = [0] + [i for i, _ in stops] + [n]
        h = np.r_[0.0, np.cumsum(v)] * dt
        dist = [h[b] - h[a] for a, b in zip(edges[:-1], edges[1:])]
        small = [k for k in range(len(dist)) if abs(dist[k]) < R['MERGE_M']]
        if not small:
            break
        k = min(small, key=lambda q: abs(dist[q]))
        left = k - 1 if k > 0 else None              # index into stops of the wobble's start
        right = k if k < len(stops) else None        # ... and of its end
        kinds = (stops[left][1] if left is not None else None, stops[right][1] if right is not None else None)
        if kinds == ('pause', 'turn'):           # a pause is kept over a turn-around beside it: it is the stop
            del stops[right]
        elif kinds == ('turn', 'pause'):
            del stops[left]
        elif left is not None and right is not None and np.sign(dist[k - 1]) == np.sign(dist[k + 1]):
            del stops[right], stops[left]
        elif right is not None and (left is None or np.sign(dist[k + 1]) == np.sign(dist[k])):
            del stops[right]
        elif left is not None:
            del stops[left]
        else:
            break
    return stops


def solve_piece(av, jerk, p0, p1, end_zero, knocks, pauses, W, R, dt, start_known=True, end_floor=True, end_height=None):
    """Stops and speed over one piece (from a known zero speed at p0 to a hard rest or a knock at p1).
    First guess: where the speed crosses zero with the drift taken out by a cycle-long moving average. Then,
    until the stops stop moving: fit the drift to them (the speed is zero at every turn-around and pause),
    take it out, find the crossings again; a pause (a quiet stretch in the hands) is a stop only if the speed
    there comes out under REST_V, else the bar was moving slowly through it (a grinding rep is quiet too)."""
    n = p1 - p0
    V0 = np.cumsum(av[p0:p1]) * dt
    solve_piece.v0 = None
    if not start_known and n * dt <= 3 * R['CLOSE_MAX']:   # (beyond that the drift would outweigh it)
        # v3.1: after a touch the bar may bounce: its speed as it leaves the floor is not known. A piece that runs
        # from one floor contact to the next starts and ends at floor height, so its mean speed is zero (the
        # floor-to-floor closure, see floor_lift); one that ends at a pause in the hands ends at zero speed
        v0 = -float(V0.mean()) if end_floor else -float(V0[-1])
        if -R['V0_TOL'] <= v0 <= R['V0_MAX']:
            V0 = V0 + max(0.0, v0)
            solve_piece.v0 = max(0.0, v0)
    cols = knock_columns(jerk, p0, p1, knocks, R)
    kk = int(W / dt)
    if n > kk and not (end_zero and n * dt < R['TOUCH_REL'] * W):
        # (a piece between two rests shorter than TOUCH_REL cycles is corrected from its rests alone, as v2)
        # (a knock inside makes a step in V0 that the average smears over a window: a local glitch only)
        dh = box2(V0, kk, True, 'zero' if end_zero else 'free')
        d = dh.copy()
        if R['EDGE']:
            # within one window of the first and the last move of the piece (the pick-up, the put-down: big
            # moves that do not repeat) the average is fooled, while the drift there has had little time to
            # grow from the rest's known zero: a straight line from the rest to the averaged drift beyond them
            first = turnarounds(V0 - dh, R['TURN_V'])
            a_ = min(n - 1, (first[0] if first else 0) + kk)
            b_ = max(0, (first[-1] if first else n) - kk)
            if b_ > a_:
                d[:a_] = dh[a_] * np.arange(a_) / a_
                i = np.arange(n - b_)
                if end_zero:
                    d[b_:] = dh[b_] + (V0[-1] - dh[b_]) * (i + 1) / (n - b_)
                else:
                    sl = (dh[b_] - dh[max(a_, b_ - kk)]) / max(1, b_ - max(a_, b_ - kk))
                    d[b_:] = dh[b_] + sl * i
        vh = V0 - d
    else:
        d, _ = drift_fit(V0, [], end_zero, cols, max(kk, n), R, dt)
        vh = V0 - d
    solve_piece.closed = None
    if end_height is not None and end_zero and n > 2:
        # v3.2: the last stretch of a set taken from a rack ends with the bar back on the same hooks, at the height it was
        # taken from: what the summed height misses there is drift, taken out as a slow change of speed that is zero at
        # both ends (where the speed is known), largest in the middle
        i = np.arange(n, dtype=float)
        shape = (i + 1) * (n - 1 - i)
        miss = float(vh.sum() * dt) - end_height
        if abs(miss) <= R['CLOSE_RACK_M']:
            vh = vh - miss / float(shape.sum() * dt) * shape
            solve_piece.closed = miss
    pz = [(a - p0, b - p0) for a, b in pauses]
    stops = sorted([(i, 'turn') for i in turnarounds(vh, R['TURN_V'])] + [((a + b) // 2, 'pause') for a, b in pz])
    K = int(R['KNOT_REL'] * W / dt)
    v, steps = vh, []
    for it in range(R['ITER'] + 1):
        if it and n > kk:
            # the moving average is fooled near a big move that does not repeat (the pick-up, the put-down):
            # take the speed as measured so far (each move zero at its stops) out of V0 first, so that only the
            # drift and the measuring errors are averaged
            est = np.zeros(n)
            edges = [0] + [i for i, _ in stops] + [n]
            for a, b in zip(edges[:-1], edges[1:]):
                if b - a < 2:
                    continue
                raw = V0[a:b] - (V0[a - 1] if a else 0.0)
                est[a:b] = raw - (raw[-1] * np.arange(1, b - a + 1) / (b - a) if (b < n or end_zero) else 0.0)
            v = V0 - box2(V0 - est, kk, True, 'zero' if end_zero else 'free')
        vt = v
        vts = {}
        if pz and not it:
            # whether the bar stopped in a pause is judged on the speed with the drift fitted through every
            # turn-around and pause (the moving average alone is too rough over a short piece)
            if R['LOO']:
                # v3.2: through every OTHER stop: a fit through the pause itself makes its own speed zero there, and a

                for a, b in pz:
                    dd, _ = drift_fit(V0, [i for i, _ in stops if not a <= i <= b], end_zero, cols, K, R, dt)
                    vts[(a, b)] = np.abs(V2.smooth(V0 - dd, max(3, int(0.1 / dt))))
            else:
                dd, _ = drift_fit(V0, [i for i, _ in stops], end_zero, cols, K, R, dt)
                vt = V0 - dd
        vs = np.abs(V2.smooth(vt, max(3, int(0.1 / dt))))
        # nearly stopped: under REST_V, or under REST_REL of how fast the bar moves in this piece, whichever is more
        rest_v = max(R['REST_V'], R['REST_REL'] * float(np.percentile(np.abs(vh), 95)))
        kept = []
        for a, b in pz:
            q = spans(vts.get((a, b), vs)[a:b] < rest_v)
            q = [(a + x, a + y) for x, y in q if (y - x) * dt >= 0.1]
            if q:
                x, y = max(q, key=lambda z: z[1] - z[0])
                # a pause the bar spends stopped from end to end is a rest just as v2 saw it
                # (else it is a slow turn-around caught in a quiet stretch: the bar stops only for an instant)
                kept.append((a, b, 'whole') if (y - x) >= 0.9 * (b - a) else (x, y, 'instant'))
        new = [((a + b) // 2, 'pause') for a, b, _ in kept]
        for i in turnarounds(v, R['TURN_V']):
            if not any(a - 1 <= i <= b + 1 for a, b, _ in kept):
                new.append((i, 'turn'))
        # a turn-around inside a pause found to be a stop is that stop
        new = wobbles(sorted(new), v, n, dt, R)
        solve_piece.kept = [(p0 + a, p0 + b, w) for a, b, w in kept if any(k == 'pause' and a <= i <= b for i, k in new)]
        if DEBUG:
            print('   iter', it, [(round((p0 + i) * dt, 2), k[0]) for i, k in new])
        if it and new == stops:
            break
        stops = new
    if not end_zero and stops and R['KNOCK_FIT']:
        # a piece that ends at a touch has no known speed at its end: the drift is fitted through its stops
        # (the speed is zero at each turn-around), so a lowering into the floor takes the drift the lift before it
        # showed, instead of none
        d, steps = drift_fit(V0, [i for i, _ in stops], False, cols, K, R, dt)
        v = V0 - d
    return v, stops, steps


def leaves_down(av, e, rate, R):
    """v3.2: whether the bar leaves a quiet stretch ending at e going down: the speed summed from its end first moves
    LEAVE_DV away from where it was within LEAVE_T, downward. (A sum over a second, not one reading: a hand's tremor on a
    loaded bar averages out, and a press slowing gently into its lockout shows the same as a sharp one.)"""
    w = np.cumsum(av[e:e + int(R['LEAVE_T'] * rate)]) / rate
    x = np.flatnonzero(np.abs(w) > R['LEAVE_DV'])
    return bool(len(x) and w[x[0]] < 0)


def rest_kinds(rest, knocks, still_gyr, hi, rate, R, av=None, on_floor=True):


    sp = spans(rest[:hi])
    hard = np.zeros(len(rest), bool)
    pauses = []
    for k, (s, e) in enumerate(sp):
        kbs = [kb for _, kb in knocks if s - int(0.5 * rate) <= kb <= s]
        after_knock = bool(kbs)
        dead = still_gyr[s:e].mean() < R['STILL_GYR']
        if 0 < k < len(sp) - 1 and av is not None and R['RACK'] and not on_floor:
            # v3.2: a set taken from a rack (or started in the hands) meets nothing rigid during its reps: a quiet stretch
            # in the middle of it is in the hands, after a knock (the chest, a rattle) or not
            after_knock = dead = False
        if 0 < k < len(sp) - 1 and av is not None and R['LEAVE']:
            # v3.2: in the middle of a set, "dead still" in the gyroscope alone is not the bar lying on something (a bar

            # lying on something only if it gained no speed between the knock and the quiet stretch (STOP_DV: a bar set
            # down lies still; one pressed off a chest has already gained a good part of its speed) and does not leave it
            # going down. Anything else is a pause, which the speed decides (a true hold comes out a stop there).
            dead = False
            if after_knock and (abs(float(av[max(kbs):s].sum()) / rate) > R['STOP_DV'] or leaves_down(av, e, rate, R)):
                after_knock = False
        if k == 0 or k == len(sp) - 1 or after_knock or dead:
            hard[s:e] = True
        else:
            pauses.append((s, e))
    if hi < len(rest):
        hard[hi:] = True
    return hard, pauses


def build_pieces(hard, knocks, hi, n, rate, R, rattles=(), W=4.0, impacts=None, on_floor=True):
    """Pieces between hard rests, cut at knocks that are not next to a rest (a touch: the bar met the floor
    and its speed after is zero), except those found to be rattles. (p0, p1, k0, k1, inside_knocks).
    v3.2: only in a set that started on the floor (on_floor, see starts_on_floor): in one that started on a rack or in
    the hands the bar meets nothing rigid during the reps (a chest, the thighs: a soft turn-around whose readings sum
    true), so no knock is cut there."""
    adj = int(R['ADJ'] * rate)
    out = []
    for s, e in spans(~hard):
        if s == 0 or e == n or s >= hi:
            continue
        inside = [(a, b) for a, b in knocks if b > s and a < e]
        cuts, keep = [], []
        short = (e - s) / rate < R['TOUCH_REL'] * W
        if impacts is not None and R['FLOOR'] and short and \
                sum(1 for a, b in inside if (a, b) in impacts and a - s >= adj) >= 2:
            short = False      # v3.1: two known ends (rests) settle one unknown, the error at one impact; a stretch

                               # instead (a knock as the bar leaves the rest it starts from is not a crash)
        for a, b in inside:
            # a stretch this short is corrected from its two rests with the error put at its knocks (v2), which
            # needs no guess about the bar's speed after a knock; only in a longer one is a knock taken as a
            # touch (the bar met the floor and stopped)
            if a - s < adj or e - b < adj or (a, b) in rattles or short or not on_floor:
                keep.append((max(a, s), min(b, e)))
            else:
                cuts.append((a, b))
        edges = [(s, 'rest')]
        for a, b in cuts:
            edges += [(a, 'knock'), (b, 'after knock')]
        edges.append((e, 'rest'))
        for (p0, k0), (p1, k1) in zip(edges[:-1], edges[1:]):
            out.append((p0, p1, k0, k1, [(a, b) for a, b in keep if a >= p0 and b <= p1]))
    return out


def solve(av, jerk, hard, pauses, knocks, hi, n, dt, W, R, impacts=None, floor=None, on_floor=True):
    """All pieces: the speed over the whole recording and the segments between stops."""
    rattles = set()
    hs = spans(hard[:hi])
    last_hard = hs[-1][0] if len(hs) >= 2 else -1
    solve.closed = None
    for _ in range(4):
        pcs = build_pieces(hard, knocks, hi, n, 1 / dt, R, rattles, W, impacts, on_floor)
        v = np.zeros(n)
        segs = []
        kept = []
        for p0, p1, k0, k1, kin in pcs:
            if k0 == 'knock':
                segs.append(dict(s=p0, e=p1, k0='knock', k1='after knock', inknock=True, d=0.0))
                continue
            if p1 - p0 < 3:
                continue
            pz = [(a, b) for a, b in pauses if a >= p0 and b <= p1]
            # (v3.2: in a set from a rack no knock is taken to have spoilt the sum (see build_pieces): a piece's leftover
            # speed is a slow drift, not a step at its knocks)
            close = None
            if not on_floor and R['CLOSE_RACK'] and k1 == 'rest' and p1 == last_hard:
                close = -float(v[:p0].sum() * dt)      # back to the height of the first rest (the rack)
            vp, stops, steps = solve_piece(av, jerk, p0, p1, k1 == 'rest', kin if on_floor else [], pz, W, R, dt,
                                           start_known=k0 != 'after knock' or not R['FLOOR'],
                                           end_floor=k1 == 'knock' or floor is None or bool(floor[min(p1, n - 1)]),
                                           end_height=close)
            if close is not None:
                solve.closed = solve_piece.closed
            kept += solve_piece.kept if pz else []
            v[p0:p1] = vp
            edges = [(p0, k0)] + [(p0 + i, k) for i, k in stops] + [(p1, k1)]
            for (a, ka), (b, kb) in zip(edges[:-1], edges[1:]):
                if b <= a:
                    continue
                seg_v = vp[a - p0:b - p0]
                if R['MEASURE'] == 1 and kb != 'knock' and not any(a <= ka_ < b for ka_, _ in kin):
                    # each move measured by itself: the speed summed from its own start, zero at both its stops
                    raw = np.cumsum(av[a:b]) * dt
                    seg_v = raw - raw[-1] * np.arange(1, b - a + 1) / (b - a)
                    v[a:b] = seg_v
                x = dict(s=a, e=b, k0=ka, k1=kb, inknock=False, d=float(seg_v.sum() * dt))
                if kb == 'knock':
                    x['arrival'] = float(vp[b - p0 - 1])
                segs.append(x)
        # a knock that did not turn the bar around (the move goes on the same way after it) was a rattle
        # and so was one the bar arrived at going up: a touch is the bar meeting the floor, coming down
        new = set(rattles)
        for j in range(len(segs) - 2):
            a, kn, b = segs[j], segs[j + 1], segs[j + 2]
            kk_ = next((k for k in knocks if k[0] == kn['s']), None) if kn['inknock'] else None
            if kn['inknock'] and a['k1'] == 'knock' and ((np.sign(a['d']) == np.sign(b['d']) and
                    min(abs(a['d']), abs(b['d'])) >= R['MERGE_M']) or (a.get('arrival', 0) > R['TURN_V'] * 5 and not (
                    impacts is not None and R['FLOOR'] and kk_ in impacts))):
                # (v3.1: "it arrived going up" rests on a sum that may have run a few seconds from a pause in the hands;
                # a hard impact at the end of a move down is taken as a touch whatever that sum says)
                if DEBUG: print("rattle", round(kn["s"]*dt,2), "a.d %.3f b.d %.3f arrival %s" % (a["d"], b["d"], a.get("arrival")))
                new.add(next(k for k in knocks if k[0] == kn['s']))
        if new == rattles:
            break
        rattles = new
    return v, segs, kept


def fit_offset(acc, u0, g0, rest, still_gyr, dt, R, prior=None):
    """The accelerometer's own offset o (in the stick's axes) makes gravity read larger or smaller with the
    stick's attitude, so the vertical acceleration is off by o . (up - up at calibration). A neutral starting estimate is refined from the recording's own dead-still rests (gravity's size against g0), pulled toward that value (OFFSET_PULL)."""
    rows, ys = [], []
    for s, e in spans(rest):
        if (e - s) * dt >= 0.3 and still_gyr[s:e].mean() < R['STILL_GYR']:
            m = acc[s:e].mean(0)
            rows.append(m / np.linalg.norm(m) - u0); ys.append(np.linalg.norm(m) - g0)
    prior = np.array(ACC_OFFSET if prior is None else prior, float)
    if not rows:
        return prior
    A_ = np.array(rows)
    y = np.array(ys)
    lam = R['OFFSET_PULL']
    return np.linalg.solve(A_.T @ A_ + lam * np.eye(3), A_.T @ y + lam * prior)


def cycle(segs, dt, R):
    big = [x for x in segs if abs(x['d']) >= R['REP_MIN_M'] and not x['inknock']]
    if len(big) < 4:
        return None
    return 2 * float(np.median([(x['e'] - x['s']) * dt for x in big]))


def clipped(h, acc, gyr, R):


    fa = h['acc_range_g'] * 9.80665 if h.get('acc_range_g') else 32767 * h['acc_to_ms2']
    fg = math.radians(h['gyr_range_dps']) if h.get('gyr_range_dps') else 32767 * h['gyr_to_rads']
    return (np.abs(acc) >= R['CLIP_FRAC'] * fa).any(1) | (np.abs(gyr) >= R['CLIP_FRAC'] * fg).any(1)


def first_up_from(V, R):
    """In a speed V summed forward from a known zero: (start, stop) of the first move up, where it has passed
    PICK_GO and then fallen to STOP_REL of its peak (REST_V at least) and turned down or stopped; None if the first
    move is not up or does not stop."""
    go = np.flatnonzero(V > R['PICK_GO'])
    if not len(go) or (V[:go[0]] < -R['PICK_GO']).any():
        return None
    M = 0.0
    i = int(go[0])
    while i < len(V):
        M = max(M, V[i])
        if V[i] <= max(R['REST_V'], R['STOP_REL'] * M):
            break
        i += 1
    if i >= len(V):
        return None
    thr = max(R['REST_V'], R['STOP_REL'] * M)
    j = i
    while j + 1 < len(V) and V[j + 1] <= thr and V[j + 1] > 0:
        j += 1
    if j + 1 < len(V) and V[j + 1] <= 0:
        return int(go[0]), j + 1                 # it turned down: the stop is where the speed crosses zero
    return int(go[0]), i + int(np.argmin(V[i:j + 1]))  # it stopped (a hold): the slowest moment


def pickup_stop(av, hard, knocks, dt, R):
    """The pick-up summed forward from the floor rest, on its own, to where it stops (at the shoulders for a
    press, at the hips for a deadlift): the bar's speed is zero there. Only in a long stretch (shorter ones are
    corrected from their two rests as v2) and only when no knock comes first."""
    sp = spans(hard)
    if len(sp) < 2:
        return None
    s, nxt = sp[0][1], sp[1][0]
    if (nxt - s) * dt < R['TOUCH_REL'] * R['WIN0']:
        return None
    V = np.cumsum(av[s:nxt]) * dt
    f = first_up_from(V, R)
    if not f:
        return None
    stop = s + f[1]
    if any(s + f[0] < a < stop for a, b in knocks) or V[:f[1]].sum() * dt < R['REP_MIN_M']:
        # (a knock before the move is under way is the bar leaving the floor; one during it spoils the sum)
        return None
    return stop


def starts_on_floor(av, s, e, dt, R):
    """v3.2: whether the set started with the bar on the floor: its first fast move after the first rest (ending at s;
    the speed summed from there, up to the last rest at e, passing PICK_GO either way) is up, a pick-up. A bar taken from
    a rack (a bench, a squat) is lifted off its hooks by a few centimetres, slowly, and its first fast move is the first
    lowering."""
    if not R['RACK']:
        return True
    V = np.cumsum(av[s:e]) * dt
    x = np.flatnonzero(np.abs(V) > R['PICK_GO'])
    return not len(x) or bool(V[x[0]] > 0)


def floor_contact(segs, main, dt, R):
    """After a lift's top: the next floor contact (the start of the knock or of the rest that ends the lowering),
    or None if the bar turned up again first (a lowering that ends in a turn-around is not a floor contact)."""
    k = next(i for i, x in enumerate(segs) if x is main)
    for y in segs[k + 1:]:
        if y['d'] > R['MERGE_M']:
            return None
        if y['k1'] in ('knock', 'rest'):
            return y['e']
    return None


def lift_end(w, R, dt):
    """Where a lift summed forward from the floor ends: once, after its peak, its speed has fallen under STOP_REL of
    that peak (REST_V at least), the top is where the speed crosses
    zero (within HOLD_MAX), unless before that it stays flat (changing by under 0.02 m/s over HOLD seconds): the bar
    held at lockout, its speed reading a small constant error; then the lift ends where the hold begins. None if the
    lift never gets going or never stops."""
    if not len(w) or w.max() <= 2 * R['TURN_V']:
        return None
    # from the lift's peak (the fastest moment before the bar comes back to the floor; the touch's ringing early on
    # is far slower), not from the first moment it passes a speed, which the ringing can do
    pk = int(np.argmax(w))
    below = np.flatnonzero(w[pk:] <= max(R['REST_V'], R['STOP_REL'] * float(w[pk])))
    if not len(below):
        return None
    i = pk + int(below[0])
    hold = max(2, int(R['HOLD'] / dt))
    look = w[i:i + int(R['HOLD_MAX'] / dt)]
    z = np.flatnonzero(look <= 0)
    j = int(z[0]) if len(z) else len(look)
    for k in range(0, max(0, j - hold)):
        seg = look[k:k + hold]
        if seg.max() - seg.min() < 0.02:
            return i + k, 'hold'
    if len(z):
        return i + j, 'turn'
    return i, 'hold'


def floor_lift(av, s, c, from_touch, clip, dt, R, am=None, g0=None, ks=None, held=None):


    gap = 0
    if from_touch and ks is not None and R['GAP']:
        gap = s - ks
    lim = (c - s) if c is not None else int(3.0 / dt)
    if lim < 3:
        return None
    V = np.cumsum(av[s:s + lim]) * dt
    out = dict(v0=0.0, how='rest' if not from_touch else None, doubts=[])
    if from_touch and held is not None and 2 < held - s <= lim:
        # it ends held still in the hands (a rest at the top): the speed is zero there, which gives the speed it left
        # the floor with from the lift alone (its own leftover end speed)
        v0 = -float(V[held - s - 1])
        if -R['V0_TOL'] <= v0 <= R['V0_MAX']:
            out.update(v0=max(0.0, v0), how='held')
            from_touch = False
    if from_touch:
        if c is not None:
            v0 = -float(V.mean())
            if -R['V0_TOL'] <= v0 <= R['V0_MAX']:
                out.update(v0=max(0.0, v0), how='closure')
                if (c - s) * dt > R['CLOSE_MAX']:
                    out['doubts'].append('the bar was %.1f s off the floor, too long to be sure how fast it left it: speed '
                                         'doubtful' % ((c - s) * dt))
            else:
                out['doubts'].append('how fast it left the floor is not known (the closure says %+.2f m/s): speed doubtful' % v0)
        else:
            out['doubts'].append('no floor contact after it to tell how fast it left the floor: speed doubtful')
    w = V + out['v0']
    le = lift_end(w, R, dt)
    if le is None:
        return None
    e, kind = le
    lift = w[:e] - (w[e - 1] * np.arange(1, e + 1) / e if kind == 'hold' else 0.0)
    if gap:
        # the touch itself (its impact and ringing, which cannot be summed): the speed there is taken back from v0 at
        # the rate the lift is gaining speed just after it, down to zero, and as zero before that (the bar on the floor)
        k5 = max(2, int(0.05 / dt))
        a0 = float(w[k5] - w[0]) / (k5 * dt) if len(w) > k5 else 0.0
        ramp = gap if a0 <= 0 else min(gap, max(1, int(out['v0'] / a0 / dt)))
        pre = np.r_[np.zeros(gap - ramp), out['v0'] * np.arange(1, ramp + 1) / (ramp + 1)]
        lift = np.r_[pre, lift]
        s -= gap
        w = np.r_[np.full(gap, np.nan), w]
        e += gap
    if e < 3:
        return None
    pk = int(np.argmax(lift))
    thr = max(0.02, R['MOVE_REL'] * float(lift[pk]))
    a = pk
    while a > 0 and lift[a - 1] > thr:
        a -= 1
    b = pk
    while b < len(lift) - 1 and lift[b + 1] > thr:
        b += 1
    b += 1
    secs = max(dt, (b - a) * dt)
    out.update(s=s, e=s + e, c=c, w=w, lift=lift, d=float(lift.sum() * dt), ms=s + a, me=s + b, secs=secs, gap=gap * dt,
               mean=float(lift[a:b].sum() * dt) / secs, peak=float(lift.max()), top=kind)
    if clip[s + a:s + b].any():
        out['doubts'].append('%d readings at the top of the range during the lift: speed doubtful' % int(clip[s + a:s + b].sum()))
    return out


def stick_turns(r, dt, R, impacts_only=False):


    U = r['U']
    n = r['n']
    k = int(0.5 / dt)
    gs = np.linalg.norm(V2.smooth(r['gyr_c'], max(3, int(0.1 / dt))), axis=1)
    sp = spans(r['floor_rest'])
    if len(sp) < 2:
        return []
    a0, a1 = sp[0][1], sp[-1][0]
    near = int(R['TURN_NEAR'] / dt)
    # (a floor touch is a knock where the maths cut the set (the bar stopped on the floor) or one next to a rest on the
    # floor; not any knock: the bar leaving the floor in a clean clanks too)
    adj = int(R['ADJ'] / dt)
    fr = spans(r['floor_rest'])
    starts = sorted({x['e'] for x in r['segs'] if not x['inknock'] and x['k1'] == 'knock'} |
                    {a for a, b in r['knocks'] if any(-adj <= s0 - b <= adj or s0 <= a <= e0 for s0, e0 in fr)} |
                    ({a for a, b in r['knocks'] if float(np.abs(r['am'][a:b + 1] - r['g0']).max()) > R['IMPACT']}
                     if impacts_only else set()))
    out = []
    i = a0
    while i < min(a1, n - k):
        ang = math.degrees(math.acos(float(np.clip(U[i] @ U[i + k], -1, 1))))
        if ang > R['STICK_TURN']:
            at_floor = any(a - 2 <= i <= a + near for a in starts) or r['floor_rest'][max(0, i - near):i + 1].any()
            fast = float(gs[i:i + k].max())
            if at_floor and fast > R['ROLL_RATE']:
                # the whole turn: the largest change of "up" from i over the next second
                j = i + int(np.argmax([U[i] @ U[q] * -1 for q in range(i, min(n, i + 2 * k))]))
                tot = math.degrees(math.acos(float(np.clip(U[i] @ U[j], -1, 1))))
                out.append(dict(i=i, j=j, deg=tot, rate=fast))
                i = j + k
                continue
        i += 5
    return out


def refind_up(U, acc, g, asm, g0, knocks, floor_rest, am, dt, R):
    """v3.1 (planning session's addition): after the stick turns on the bar, "up" is not trusted through the turn.
    It is found again from gravity at the first usable moment after it: a stretch of at least REFIND_T where the
    acceleration's size is within ACC_TOL of gravity and the stick turns slowly (a pause, a hold at lockout, the bar on
    the floor); from there it is carried by the gyroscope backward to the turn and forward, blended into the old "up"
    by the next rest on the floor (where that one was pulled to gravity anyway). Returns the new U and, per turn,
    (turn index, end index, anchor index or None, degrees between the tracked and the re-found "up" at the anchor).
    Before the turn "up" is carried forward only, from the last rest on the floor."""
    U = U.copy()
    n = len(U)
    fake = dict(U=U, n=n, gyr_c=g, floor_rest=floor_rest, knocks=knocks, segs=[], am=am, g0=g0)
    # touches before the maths has cut the set: impacts, and knocks next to a rest on the floor
    R2 = dict(R)
    turns = stick_turns(fake, dt, R2, impacts_only=True)
    out = []
    gsm = np.linalg.norm(V2.smooth(g, max(3, int(R['WINDOW'] / dt))), axis=1)
    asz = np.linalg.norm(asm, axis=1)
    quiet = (np.abs(asz - g0) < R['ACC_TOL']) & (gsm < R['GYRO_TOL'])
    k = max(2, int(R['REFIND_T'] / dt))
    fr = spans(floor_rest)
    for t in turns:
        j = t['j']
        # before the turn: "up" carried forward from the last rest on the floor only (v2 blends in a run backward from the
        # next rest, which crosses the turn and brings its error, if any, to the reps before it)
        prv = max([(a, b) for a, b in fr if b <= t['i']], default=None, key=lambda q: q[1])
        if prv is not None:
            pa, prv = prv
            uu = acc[max(pa, prv - int(0.25 / dt)):prv].mean(0)       # gravity's direction at the end of that rest
            uu = uu / np.linalg.norm(uu)
            for i in range(prv, t['i'] + 1):
                uu = V2.turn(uu, g[i], dt)
                uu /= np.linalg.norm(uu)
                U[i] = uu
        nxt = next((a for a, b in fr if a > j), n)
        q = V2.long_runs(quiet[j:nxt], k)
        idx = np.flatnonzero(q)
        if not len(idx):
            out.append((t['i'], j, None, None, t))
            continue
        a0 = j + int(idx[0])
        a1 = a0 + k
        m = acc[a0:a1].mean(0)
        u = m / np.linalg.norm(m)
        ang = math.degrees(math.acos(float(np.clip(u @ U[a0], -1, 1))))
        # backward to the turn's end, forward to the next rest on the floor
        uu = u.copy()
        for i in range(a0, j - 1, -1):
            U[i] = uu
            uu = V2.turn(uu, -g[i], dt)
            uu /= np.linalg.norm(uu)
        uu = u.copy()
        for i in range(a0, nxt):
            w = (i - a0 + 1) / (nxt - a0 + 1)
            v = (1 - w) * uu + w * U[i]
            U[i] = v / np.linalg.norm(v)
            uu = V2.turn(uu, g[i], dt)
            uu /= np.linalg.norm(uu)
        out.append((t['i'], j, a0, ang, t))
    return U, out


def analyze(h, rate, acc, gyr, rules=None, cal=None, exercise=None):


    acc_raw = acc
    R = dict(RULES)
    if rules:
        R.update(rules)
    dt = 1.0 / rate
    n = len(acc)
    if cal is None:
        cal_used, cal_src = h.get('cal'), 'the recording\'s header'
    else:
        cal_used, cal_src = (cal or None), 'the file given with --cal'
    if cal_used:
        acc = liftcal.apply(acc, cal_used)          # before anything else
        bias, bias_from = V2.gyro_bias(gyr, dt, cal_used['gyr_rads'], 'the calibration')
        prior = np.zeros(3)                        # in place of the guessed ACC_OFFSET
    else:
        bias, bias_from = V2.gyro_bias(gyr, dt)
        prior = np.array(ACC_OFFSET)
    g = gyr - bias
    am = np.linalg.norm(acc, axis=1)
    jerk, knock, knocks = V2.find_knocks(am, dt, R)
    rest0, asm, g_c = V2.find_rests(acc, g, am, jerk, knock, dt, R)
    g0, cal = V2.calibrate(acc, g, rest0, dt, R)
    U = V2.up_direction(acc, g, asm, rest0, dt, R)
    u0 = U[cal['start']:cal['end']].mean(0) if cal else U[0]
    u0 = u0 / np.linalg.norm(u0)
    fall = find_fall(acc, g, rate, R)
    hi = fall['i'] if fall else n
    still_gyr = np.linalg.norm(V2.smooth(g, max(3, int(0.25 * rate))), axis=1)
    o = fit_offset(acc, u0, g0, rest0, still_gyr, dt, R, prior) if R['OFFSET_PULL'] < 1e6 else np.zeros(3)
    av0 = np.einsum('ij,ij->i', acc, U) - g0          # (v3.2: for how the bar leaves each quiet stretch)
    sp0 = spans(rest0[:hi])
    on_floor = starts_on_floor(av0, sp0[0][1], sp0[-1][0], dt, R) if len(sp0) >= 2 else True
    hard, pauses = rest_kinds(rest0, knocks, still_gyr, hi, rate, R, av0, on_floor)
    refound = []
    if R['REFIND']:
        U, refound = refind_up(U, acc, g, asm, g0, knocks, hard.copy(), am, dt, R)
    av = np.einsum('ij,ij->i', acc, U) - g0 - (U - u0) @ o
    floor_rest = hard.copy()
    av[hard] = 0.0
    clip = clipped(h, acc, gyr, R)
    # v3.1: the pick-up summed forward from the floor rest on its own, to its stop, where the speed is held at zero

    ps = pickup_stop(av, hard, knocks, dt, R) if R['PICKSTOP'] else None
    if ps is not None:
        hard[ps:ps + 2] = True
    impacts = {(a, b) for a, b in knocks if float(np.abs(am[a:b + 1] - g0).max()) > R['IMPACT']}
    W = R['WIN0']
    for it in range(4):
        v, segs, kept = solve(av, jerk, hard, pauses, knocks, hi, n, dt, W, R, impacts, floor_rest, on_floor)
        P = cycle(segs, dt, R)
        W1 = min(R['WIN_MAX'], max(R['WIN_MIN'], R['WIN_REL'] * P)) if P else W
        if abs(W1 / W - 1) < 0.1:
            break
        W = W1
    # the pauses found to be real (the bar stopped in the hands) are rests: the speed is zero all through
    # the part of them where it came out under REST_V (as v2, which found that a pause in the hands reads
    # gravity a little low, so summing through it goes wrong)
    if kept:
        for a, b, how in kept:
            if how == 'whole':
                hard[a:b] = True
            else:
                m = (a + b) // 2
                hard[m:m + 2] = True
        av[hard] = 0.0
        v, segs, _ = solve(av, jerk, hard, [], knocks, hi, n, dt, W, R, impacts, floor_rest, on_floor)
    if ps is not None:
        for x in segs:
            if x['s'] in (ps, ps + 2):
                x['k0'] = 'stop'
            if x['e'] == ps:
                x['k1'] = 'stop'
    hgt = np.cumsum(v) * dt
    base = float(hgt[cal['start']:cal['end']].mean()) if cal else 0.0
    hgt = hgt - base
    r = dict(rules=R, bias=bias, bias_from=bias_from, g0=g0, offset=o, calibration=cal, still=hard, pauses=pauses,
             knocks=knocks, az=av, v=v, h=hgt, segs=segs, window=W, fall=fall, rate=rate, n=n, U=U, u0=u0,
             floor_rest=floor_rest, clip=clip, gyr_c=g, pick_stop=ps, am=am, refound=refound, base=base, entered=h.get('reps') or 0,
             cal=cal_used, cal_src=cal_src if cal_used else None, on_floor=on_floor, closed=solve.closed)
    r.update(the_set(r, R))
    if exercise:
        learned(r, acc_raw, exercise, R)
    return r


def learned(r, acc_raw, exercise, R):
    """The learned layer (learn.py): counts r again by the exercise's profile when it has one in use; otherwise says that
    the exercise is not learned yet and how regular v3.2's reps look. Anything going wrong here leaves v3.2's result as
    it is, with the reason said (this file runs live on every recording that arrives)."""
    r['exercise'] = exercise
    try:
        import learn
        if r['fall']:
            r.update(counted_by='the general method (v3.2): the stick moved or fell', confidence='low',
                     confidence_words='the stick moved or fell: no reps are counted after it')
            return
        prof = learn.load_profile(exercise)
        if prof and prof.get('use'):
            learn.apply_profile(r, acc_raw, prof, R)
            return
        level, words = learn.general_words(r, acc_raw, exercise)
        r.update(counted_by='the general method (v3.2): %s' % ('"%s" not learned yet' % exercise if not prof else
                                                               'the profile of "%s" is not in use' % exercise),
                 confidence=level, confidence_words=words)
    except Exception as e:      # noqa: BLE001 (never let the learned layer break the live maths)
        r.update(counted_by='the general method (v3.2): the learned layer failed (%s: %s)' % (type(e).__name__, e),
                 confidence='low', confidence_words='the learned layer failed; v3.2\'s count stands')


def group_moves(segs, v, dt, R):
    """Moves: each segment of at least REP_MIN_M with the smaller ones beside it (a set-down after a lift, a
    lift-off before a lowering): they join the move before them, unless a rest lies between, then the one after."""
    segs = [x for x in segs if not x['inknock']]
    moves = []
    pending = []
    for x in segs:
        if abs(x['d']) >= R['REP_MIN_M']:
            m = dict(parts=pending + [x], main=x)
            pending = []
            moves.append(m)
        elif moves and x['k0'] != 'rest' and moves[-1]['parts'][-1]['e'] >= x['s'] - 2 and \
                moves[-1]['parts'][-1]['k1'] != 'rest':
            moves[-1]['parts'].append(x)
        else:
            pending.append(x)
    for m in moves:
        p = m['parts']
        x = m['main']
        # the moving part: from where the speed passes MOVE_REL of its peak to where it falls back under it
        sg = 1 if x['d'] > 0 else -1
        vv = sg * v[x['s']:x['e']]
        pk = int(np.argmax(vv))
        thr = max(0.02, R['MOVE_REL'] * float(vv[pk]))
        a = pk
        while a > 0 and vv[a - 1] > thr:
            a -= 1
        b = pk
        while b < len(vv) - 1 and vv[b + 1] > thr:
            b += 1
        b += 1
        secs = max(dt, (b - a) * dt)
        m.update(s=p[0]['s'], e=p[-1]['e'], d=float(sum(q['d'] for q in p)), up=x['d'] > 0, k0=p[0]['k0'],
                 k1=p[-1]['k1'], ms=x['s'] + a, me=x['s'] + b, secs=secs, mean=float(vv[a:b].sum() * dt) / secs,
                 peak=float(vv.max()), arrival=p[-1].get('arrival'))
    return moves


def runs_of(spans_, R):
    """v3.2: lifts (start, end) in order into runs: a run ends where the pause from one lift's end to the next one's start
    is more than RUN_GAP times the middle pause of the set. Lists of indices; one run when there are under 3 lifts."""
    if len(spans_) < 3:
        return [list(range(len(spans_)))] if spans_ else []
    gaps = [b[0] - a[1] for a, b in zip(spans_[:-1], spans_[1:])]
    G = float(np.median(gaps))
    out = [[0]]
    for i, gp in enumerate(gaps):
        if G > 0 and gp > R['RUN_GAP'] * G:
            out.append([])
        out[-1].append(i + 1)
    return out


def the_set(r, R):
    """The set's structure (pick-up, reps, put-down), the numbers per rep, partial reps, and what can be trusted."""
    dt = 1 / r['rate']
    out = dict(moves=[], reps=[], partials=[], full=[], pickup=[], putdown=[], order=None, flags=[], said=[],
               set_trust='good', notes=[], turns=[], setup=[], runs=[])
    if r['fall']:
        out['flags'].append('the stick moved or fell at %.1f s (%s): no reps reported' % (r['fall']['i'] * dt, r['fall']['why']))
        out['set_trust'] = 'the stick moved or fell'
        out['moves'] = group_moves(r['segs'], r['v'], dt, R)
        return out
    mv = group_moves(r['segs'], r['v'], dt, R)
    out['moves'] = mv
    if len(mv) < 2:
        out['notes'].append('fewer than two moves: no set found')
        return out
    # the size of a rep: the middle of the up moves after the first (the lifts; lowerings can read badly where
    # the bar meets the floor, and the first up move may be the pick-up)
    later_ups = [abs(m['d']) for m in mv[1:] if m['up'] and abs(m['d']) >= R['REP_MIN_M']]
    L = float(np.median(later_ups)) if len(later_ups) >= 2 else float(np.median([abs(m['d']) for m in mv]))
    out['typical'] = L
    rep_sized = lambda m: abs(abs(m['d']) / L - 1) <= R['SIZE_TOL']
    big = lambda m: abs(m['d']) >= R['REP_REL'] * L
    # the pick-up: the first move, if it goes up from the floor. It is rep 1 instead (a deadlift, a row from the
    # floor, floor-to-table) when it is rep-sized and the lifts start from a rest: each rep is then up and down.
    # Else the reps start after it.
    k = 0
    first = mv[0]
    ups = [m for m in mv if m['up']]
    # (v3.1: from a rest only. A lift ending in a pause is no sign: a Romanian deadlift held at lockout ends in one too,

    paused = np.mean([m['k0'] == 'rest' for m in ups]) if ups else 0
    if first['up'] and not (rep_sized(first) and paused >= 0.5):
        k = 1
        out['pickup'] = [first]
        while k < len(mv) and not big(mv[k]):
            out['pickup'].append(mv[k])
            k += 1
    # v3.2: the set-up. Lifts fall into runs (a pause several times longer than the others between two lifts ends a
    # run: changing legs, a breath). A lift that only gets the bar to where the reps happen (into the Zercher hold, to
    # the shoulders) stands apart in time before the series: the series begins with the first run that holds more than
    # LEAD_REL times as many lifts as everything before it, and the lifts before it are the set-up, not reps. A first

    # the next at the series' own pace, so it is in the first run and stays a rep.
    out['setup'] = []
    if R['SETUP']:
        lifts = [j for j in range(k, len(mv)) if mv[j]['up'] and big(mv[j])]
        runs_ = runs_of([(mv[j]['ms'], mv[j]['me']) for j in lifts], R)
        for q in range(1, len(runs_)):
            before = sum(len(x) for x in runs_[:q])
            if len(runs_[q]) > R['LEAD_REL'] * before:
                k1 = lifts[runs_[q - 1][-1]] + 1
                out['setup'] = mv[k:k1]
                k = k1
                while k < len(mv) and not big(mv[k]):
                    out['setup'].append(mv[k])
                    k += 1
                break
    last = max([j for j in range(k, len(mv)) if mv[j]['up'] and rep_sized(mv[j])], default=None)
    if last is not None and last + 1 < len(mv) and not mv[last + 1]['up'] and big(mv[last + 1]) and \
            (k < len(mv) and mv[k]['up']) and rep_sized(mv[last + 1]):
        last += 1                    # up-first: the last lift's own lowering belongs to the set
    if last is None:
        out['notes'].append('no moves of a repeated size after the pick-up: no reps')
        return out
    core = mv[k:last + 1]
    out['putdown'] = mv[last + 1:]
    out['order'] = 'up-first' if core[0]['up'] else 'down-first'
    segs = [x for x in r['segs'] if not x['inknock']]
    clip = r['clip']
    v = r['v'].copy()
    reps = []
    for j, m in enumerate(core):
        if not m['up'] or not big(m):
            continue
        if out['order'] == 'up-first':
            low = core[j + 1] if j + 1 < len(core) and not core[j + 1]['up'] else None
        else:
            low = core[j - 1] if j > 0 and not core[j - 1]['up'] else None
        net = m['d']
        if out['order'] == 'down-first' and R['TOP_END']:
            # v3.2: in a down-first set a lift ends at its top: a small move down after it (the bar set back on the
            # rack's hooks after the last press) belongs to the put-down, not to the lift's range
            k_ = m['parts'].index(m['main'])
            net = float(sum(q['d'] for q in m['parts'][:k_ + 1]))
        rep = dict(move=m, net=net, start=m['ms'], end=m['me'], seconds=m['secs'], mean=m['mean'], peak=m['peak'],
                   lowering=None, low=low, low_how=None, bottom=float(r['h'][m['s']]), notes=[], doubts=[],
                   range_doubts=[], sure=True, speed_sure=True, floor=None)
        # 1. a lift from the floor that turns round at the top: measured forward from the floor on its own
        # (from a touch, a top that is a rest held in the hands counts as a turn-around; a lift from a rest to a rest is
        # measured between its two rests, as v2, which knows both ends)
        from_floor = m['k0'] == 'after knock' or (m['k0'] == 'rest' and r['floor_rest'][max(0, m['s'] - 1)])
        if R['FLOOR'] and from_floor and (m['k1'] in ('turn', 'pause') or (
                m['k0'] == 'after knock' and m['k1'] == 'rest' and not r['floor_rest'][min(m['e'], r['n'] - 1)])):
            c = floor_contact(segs, m['main'], dt, R)
            ks = next((a for a, b in r['knocks'] if abs(b - m['s']) <= 2), None)
            held = m['e'] if m['k1'] == 'rest' else None
            if c is None and held is not None:
                c = held + int(3.0 / dt)       # (only bounds the sum; the lift ends at the hold)
            fl = floor_lift(r['az'], m['s'], c if c is None or c <= r['n'] else r['n'], m['k0'] == 'after knock', clip,
                            dt, R, r['am'], r['g0'], ks, held)
            if fl:
                rep.update(net=fl['d'], start=fl['ms'], end=fl['me'], seconds=fl['secs'], mean=fl['mean'], peak=fl['peak'],
                           floor=fl)
                rep['doubts'] += fl['doubts']
                v[fl['s']:fl['e']] = fl['lift']
                if c is not None:
                    # the lowering after it, for the picture only (not measured): the speed with the same bounce
                    # offset, bent evenly so that the height is back at the floor at the contact
                    lw = fl['w'][fl['e'] - fl['s']:c - fl['s']].copy()
                    if len(lw) > 1:
                        hc = fl['d'] + lw.sum() * dt
                        T = len(lw) * dt
                        lw -= 2 * hc / T ** 2 * np.arange(1, len(lw) + 1) * dt
                        v[fl['e']:c] = lw
        if m['k0'] == 'rest':
            rep['notes'].append('from a rest')
        elif m['k0'] == 'after knock':
            rep['notes'].append(('from a touch on the floor, left it at %.2f m/s' % rep['floor']['v0'])
                                if rep['floor'] and rep['floor']['how'] in ('closure', 'held') else 'from a touch on the floor')
        elif m['k0'] == 'stop':
            rep['notes'].append('from the stop after the pick-up')
        else:
            rep['notes'].append('touch-and-go' if m['k0'] == 'turn' else 'from a pause')
        am = r['am']
        inside = [a for a, b in r['knocks'] if rep['start'] + int(0.15 / dt) < a < rep['end'] - int(0.05 / dt)
                  and float(np.abs(am[a:b + 1] - r['g0']).max()) > R['IMPACT']]
        if inside:
            rep['doubts'].append('a knock during the lift: speed doubtful')
        if not rep['floor'] and clip[rep['start']:rep['end']].any():
            rep['doubts'].append('%d readings at the top of the range during the lift: speed doubtful' %
                                 int(clip[rep['start']:rep['end']].sum()))
        # 2. the lowering beside it: measured and compared only when it turns round at the bottom; one that ends
        # on the floor (a touch, a crash, a set-down) has no known end speed and is not measured
        if low is not None:
            floor_low = low['k1'] in ('knock', 'rest') and (rep['floor'] is not None or low['k1'] == 'knock')
            if floor_low:
                rep['low_how'] = 'floor'
            else:
                rep['low_how'] = 'measured'
                rep['lowering'] = abs(low['d'])
                rep['diff'] = abs(rep['net'] - abs(low['d'])) / ((rep['net'] + abs(low['d'])) / 2)
                if rep['diff'] > R['LOWER_TOL']:
                    rep['doubts'].append('lift and lowering differ by %.0f %%: speed doubtful' % (100 * rep['diff']))
        reps.append(rep)
    # a lowering onto the floor outside those (the first one of a down-first set, after the pick-up): for the
    # picture only, bent evenly so that the height is back at the floor (the first rest) where it lands
    if mv[0]['up']:
        covered = np.zeros(len(v), bool)
        for rep in reps:
            if rep['floor']:
                covered[rep['floor']['s']:rep['floor']['c'] or rep['floor']['e']] = True
        base = float((np.cumsum(v) * dt)[r['calibration']['start']:r['calibration']['end']].mean()) if r['calibration'] else 0.0
        for rep in reps:
            low = rep['low']
            if low is not None and rep['low_how'] == 'floor' and not covered[low['s']:low['e']].any() and low['e'] - low['s'] > 1:
                hs = float(np.sum(v[:low['s']]) * dt) - base
                lw = v[low['s']:low['e']]
                T = len(lw) * dt
                extra = float(lw.sum() * dt) + hs
                v[low['s']:low['e']] = lw - 2 * extra / T ** 2 * np.arange(1, len(lw) + 1) * dt
    r['v'] = v
    hgt = np.cumsum(v) * dt
    r['h'] = hgt - (float(hgt[r['calibration']['start']:r['calibration']['end']].mean()) if r['calibration'] else 0.0)
    for rep in reps:
        rep['bottom'] = float(r['h'][rep['move']['s']])
    # 3. partial reps: a lift well short of the middle of the others
    for x in reps:
        others = [y['net'] for y in reps if y is not x]
        # (a lift whose bounce speed is not known reads short by that speed times its time: its range is only a lower
        # bound, so it is not called partial; its speed is doubtful)
        unknown = any('left the floor' in d for d in x['doubts'])
        x['partial'] = len(others) >= 2 and not unknown and x['net'] < (1 - R['PARTIAL']) * float(np.median(others))
    full = [x for x in reps if not x['partial']]
    partials = [x for x in reps if x['partial']]
    for i, x in enumerate(reps, 1):
        x['no'] = i
        if x['partial']:
            x['notes'].insert(0, 'PARTIAL (%.0f %% of the others)' % (100 * x['net'] / float(np.median(
                [y['net'] for y in reps if y is not x]))))
    if full:
        med = float(np.median([x['net'] for x in full]))
        for x in reps:
            x['off'] = x['net'] / med - 1
            if not x['partial'] and abs(x['off']) > R['SPREAD_TOL']:
                t = '%s than the others by %.0f %%' % ('shorter' if x['off'] < 0 else 'longer', 100 * abs(x['off']))
                x['range_doubts'].append(t + (': it may hold part of another move' if x['off'] > 0 else ''))
        out['median'] = med
        out['spread'] = max(abs(x['off']) for x in full)
        diffs = [x['diff'] for x in full if 'diff' in x]
        out['lowering_diff'] = float(np.median(diffs)) if diffs else None
    for x in reps:
        x['speed_sure'] = not x['doubts']
        x['sure'] = x['speed_sure'] and not x['range_doubts']
    # v3.2: the runs the reps fall into (reported, nothing counted differently): full reps per run
    rr = runs_of([(x['start'], x['end']) for x in reps], R)
    out['runs'] = [sum(1 for i in q if not reps[i]['partial']) for q in rr] if len(rr) >= 2 else []
    for q, run in enumerate(rr):
        for i in run:
            reps[i]['run'] = q + 1
    # 4. the stick turning on the bar
    turns = stick_turns(r, dt, R)
    out['turns'] = turns
    last_lift = reps[-1]['end'] if reps else None
    for t in turns:
        before = [x for x in reps if x['end'] <= t['i']]
        during = last_lift is not None and t['i'] < last_lift
        out['said'].append('the stick turned %.0f degrees on the bar at %.1f s, at a floor touch (up to %.0f rad/s: the '
                           'bar itself cannot roll that fast)%s' % (
                               t['deg'], t['i'] * dt, t['rate'],
                               ('; the %d reps before it are not affected, a lift under way as it turned is doubtful, later '
                                'ones are measured with the stick in its new place' % len(before))
                               if during else ', after the last lift: the reps are not affected'))
        rf = next((q for q in r.get('refound', []) if abs(q[0] - t['i']) < int(0.5 / dt)), None)
        if rf is not None and during:
            out['said'].append(('"up" found again from gravity at %.1f s, %.0f degrees from where the gyroscope had carried it; '
                                'the lifts after it are measured with that (less sure)' % (rf[2] * dt, rf[3]))
                               if rf[2] is not None else '"up" could not be found again after the turn (no quiet moment '
                               'before the next rest on the floor): the lifts after it are measured with the gyroscope\'s "up"')
        for x in reps:
            s0 = x['floor']['s'] if x['floor'] else x['move']['s']
            if s0 - int(R['TURN_NEAR'] / dt) <= t['i'] <= x['end']:
                # the turn itself moves the chip against the bar (16 rad/s at 3 cm is 8 m/s^2): this lift's sum holds it
                x['doubts'].append('the stick turned on the bar as this lift began: speed doubtful')
                x['speed_sure'] = x['sure'] = False
            elif x['start'] > t['i']:
                x['notes'].append('after the stick turned' + (', "up" found again (less sure)' if rf is not None and
                                                               rf[2] is not None else ''))
                x['after_turn'] = True
    # 5. the speeds a lifter uses: per set the best, the last, the loss between them, the slowest
    if full:
        sure = [x for x in full if x['speed_sure']]
        lastr = full[-1]
        # the best among the reps whose speed is sure
        best = max(sure or full, key=lambda x: x['mean'])
        slow = min(full, key=lambda x: x['mean'])
        slow['slowest'] = True
        out.update(best=best, last=lastr, slowest=slow, loss=max(0.0, 1 - lastr['mean'] / best['mean']))
    # 6. trust, about what matters: the count, then the speeds
    n_doubt = sum(not x['speed_sure'] for x in full)
    entered = r.get('entered') or 0
    why = []
    if any(t['i'] < last_lift for t in turns) if last_lift is not None else False:
        out['set_trust'] = 'the stick turned on the bar'
    elif entered and reps and entered not in (len(full), len(reps)):
        out['set_trust'] = 'rep count doubtful'
        why.append('%d reps found%s, %d entered on the stick' % (
            len(full), (' + %d partial' % len(partials)) if partials else '', entered))
    elif full and (n_doubt >= R['SPEED_DOUBT'] * len(full) or not out['best']['speed_sure'] or not out['last']['speed_sure']):
        # the set's own speed figures (best, last, the loss between them) are doubtful when either rep they rest on is,
        # or when a third of the reps are
        out['set_trust'] = 'speeds doubtful'
        why.append('%d of %d full reps have a doubtful speed%s' % (
            n_doubt, len(full), '' if out['last']['speed_sure'] else ', the last among them'))
    out['why'] = why
    # closure: a set that starts and ends with the bar dead still on the floor should end at the height it started
    sp = spans(r['floor_rest'])
    if len(sp) >= 2:
        out['closure'] = float(r['h'][sp[-1][0]:sp[-1][1]].mean())
        out['closure_moves'] = len(mv)
    out['reps'] = reps
    out['full'] = full
    out['partials'] = partials
    return out
