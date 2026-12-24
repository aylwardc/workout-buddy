import math
import os
import sys

import numpy as np

LIFT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if LIFT not in sys.path:
    sys.path.insert(0, LIFT)
import analyze as A  # noqa: E402
import liftcal  # noqa: E402

FS = 50.0            # readings a second in the page: smooth enough to watch at 2x, a fifth of the 200 recorded
BAR_M = 2.2          # an Olympic bar's length; an ASSUMPTION (said on the page): only used to turn a tilt into cm
NOT_LEVEL_DEG = 30.0  # a bar is held level: with its axis 30 degrees from level the ends of a 2.2 m bar would be 1.1 m
                     # apart, which nobody lifts. The stick's main turning axis further from level than this, most of

                     # on bars 0 to 18)
AGREE_DEG = 10.0     # the bar's axis found two ways (the gyroscope, the rests) further apart than this: tilt not trusted
REST_SPREAD_DEG = 20.0  # rests at roll angles this far apart fix the bar's axis by themselves (the study's rule)
X_ALONG = math.cos(math.radians(45))
PAUSE_REL = A.RULES['MOVE_REL']   # tempo: a half "moves" while faster than this share of its own peak speed, the
PAUSE_FLOOR = 0.02   # same rule (and the same 0.02 m/s floor) that gives a lift's seconds in analyze.py and the sheet's
                     # "Lift time (s)"; the time between two halves' moving parts, slower than that, is a pause
SMOOTH_S = 0.10      # the slowest point is looked for on the speed smoothed over 0.1 s (a tenth of a typical lift)
DIP_MIN = 0.03       # m/s: a slowest point is a DIP: the lift slowed and then sped up again, by at least this much and
DIP_REL = 0.10       # by a tenth of the slower of the two speeds either side; a smaller dip is not marked (chosen so
                     # that only a clear slow-down counts; not checked against a video)
DIP_EDGE = 0.05      # ... and it lies between 5 % and 95 % of the way up (the turn-arounds at either end are not dips)
CURVE_STEP = 2       # speed against height: one speed every 2 % of the rep's range (51 points a rep)
LINE_PTS = 51        # tilt and spin across a rep: 51 points
AGREE = 0.20         # a closed rep's up-and-down range within a fifth of the maths' own lift range (analyze.py's
                     # LOWER_TOL: a lift and its lowering may differ by a fifth): the closed path is trusted


class NotARecording(Exception):
    """The file cannot be read as a Lift recording, or holds too little to replay."""


# ------------------------------------------------------------------ the recording and analyze.py's result
def analyse(path, exercise=None, cal=None):
    """The readings and what analyze.py found. cal: a calibration (liftcal dict), None = the recording's own header."""
    import contextlib
    import io
    try:
        with contextlib.redirect_stdout(io.StringIO()):     # the reader prints and exits on a file it cannot read
            h, rate, acc, gyr = A.read_bin(path)
    except (Exception, SystemExit) as e:  # noqa: BLE001 (any broken file: a clear reason, never a crash)
        raise NotARecording('not a Lift recording (%s)' % type(e).__name__) from None
    if rate is None or not rate > 0 or len(acc) < 2 * rate:
        raise NotARecording('too short to replay (%d readings)' % len(acc))
    r = A.analyze(h, rate, acc, gyr, None, cal, exercise or None)
    pre = (rate, acc, r)
    if r.get('cal'):
        acc = liftcal.apply(acc, r['cal'])
    reps = []
    for x in r['reps']:
        reps.append(dict(start=int(x['start']), end=int(x['end']), mean=float(x['mean']), peak=float(x['peak']),
                         net=float(x['net']), partial=bool(x['partial']), seconds=float(x['seconds']),
                         speed_sure=bool(x.get('speed_sure', True))))
    best = r.get('best')
    return dict(path=path, h=h, rate=float(rate), acc=np.asarray(acc, float), gyr=np.asarray(r['gyr_c'], float),
                U=np.asarray(r['U'], float), g0=float(r['g0']), height=np.asarray(r['h'], float),
                v=np.asarray(r['v'], float), still=np.asarray(r['still'], bool),
                floor_rest=np.asarray(r['floor_rest'], bool), fall=r['fall'], knocks=list(r['knocks']), reps=reps,
                n=int(r['n']), order=r.get('order'), trust=r.get('set_trust'), runs=r.get('runs') or [],
                am=np.asarray(r['am'], float), counted_by=r.get('counted_by'), confidence=r.get('confidence'),
                full=len(r['full']), partials=len(r['partials']),
                best=float(best['mean']) if best else None,
                last=float(r['last']['mean']) if r.get('last') else None, loss=r.get('loss'), pre=pre)


# ------------------------------------------------------------------ which of the stick's axes lies along the bar
def runs(mask):
    out = []
    i, n = 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]:
                j += 1
            out.append((i, j))
            i = j
        else:
            i += 1
    return out


def knock_mask(d, after=0.25):
    m = np.zeros(d['n'], bool)
    k = int(after * d['rate'])
    for a, b in d['knocks']:
        m[max(0, a - 2):min(d['n'], b + k)] = True
    return m


def used_end(d):
    return d['fall']['i'] if d['fall'] else d['n']


def gyro_axis(d, lo=0.3):
    """Main turning axis over the readings turning faster than lo rad/s, the ringing after knocks left out (a bar turns
    mostly about its own long axis: picked up, racked, rolled in the hands)."""
    w = d['gyr'][:used_end(d)]
    ok = np.linalg.norm(w, axis=1) > lo
    ok &= ~knock_mask(d)[:len(w)]
    W = w[ok]
    if len(W) < 20:
        return None
    ev, V = np.linalg.eigh(W.T @ W)
    a = V[:, -1]
    a = a * np.sign(a[np.argmax(np.abs(a))])
    return dict(axis=a, share=float(ev[-1] / ev.sum()), n=int(ok.sum()))


def rest_gravity(d, min_s=0.5, hard_only=False):
    """Mean gravity direction (stick axes) at each quiet stretch: [(start, end, unit vector)]."""
    m = d['floor_rest'] if hard_only else d['still']
    out = []
    for a, b in runs(m[:used_end(d)]):
        if (b - a) / d['rate'] < min_s:
            continue
        g = d['acc'][a:b].mean(0)
        out.append((a, b, g / np.linalg.norm(g)))
    return out


def rest_axis(rests):
    """A bar lying on a rack or the floor is level: its axis is square to gravity at every rest; rests at two or more
    roll angles fix it (the direction square to all of them)."""
    if len(rests) < 2:
        return None
    G = np.array([g for *_, g in rests])
    ev, V = np.linalg.eigh(G.T @ G)
    a = V[:, 0]
    a = a * np.sign(a[np.argmax(np.abs(a))])
    spread = max(np.degrees(np.arccos(np.clip(x @ y, -1, 1))) for x in G for y in G)
    return dict(axis=a, spread_deg=float(spread))


def ang(a, b):
    return float(np.degrees(np.arccos(min(1.0, abs(float(a @ b))))))


def bar_axis(d):
    """Was the stick on a bar, and which of its axes lay along it? Returns dict:
      on_bar: 'yes' | 'no' | 'unknown';  axis (stick axes) or None;  how (words);  other_deg (the other method's angle
      to it, None if only one method could fix it);  tilt_trusted (bool);  level_deg (the axis' median angle to level
      while moving);  words (one plain sentence for the page)."""
    G = gyro_axis(d)
    end = used_end(d)
    U = d['U'][:end]
    moving = np.linalg.norm(d['gyr'][:end], axis=1) > 0.3
    if moving.sum() < 20:
        moving = np.ones(end, bool)

    def level(ax):
        return float(np.median(np.degrees(np.arcsin(np.clip(np.abs(U[moving] @ ax), 0, 1)))))
    # The test of "on a bar" is the GYROSCOPE's axis: on a bar the stick turns mostly about the bar's long axis, and a bar
    # is held level. (The rests cannot tell: an axis found from them is square to gravity, so level by construction.)
    if G is None:
        return dict(on_bar='unknown', axis=None, how='not found', other_deg=None, tilt_trusted=False, level_deg=None,
                    words='Whether the stick was on a bar could not be told from this recording (it hardly turned), so '
                          'only height and speed are shown.')
    lvl = level(G['axis'])
    if lvl > NOT_LEVEL_DEG:
        return dict(on_bar='no', axis=None, how='from the gyroscope', other_deg=None, tilt_trusted=False, level_deg=lvl,
                    words='Not on a bar: the axis the stick turned about sat %.0f\u00b0 from level through the set, and '
                          'a bar is held level (a pocket, a wrist or the body moves like this). Only height and speed '
                          'are shown.' % lvl)
    R = None
    for hard in (True, False):
        rs = rest_gravity(d, 0.5, hard_only=hard)
        RR = rest_axis(rs)
        if RR and RR['spread_deg'] >= REST_SPREAD_DEG:
            R = (RR, len(rs))
            break
    # which axis to draw the tilt about: the rests' where they fix it (unless the gyroscope's is all but certain), as the
    # study found best; the other method is the check
    if R and G['share'] < 0.995:
        a, how = R[0]['axis'], 'from where it lay still (%d rests, rolled %.0f\u00b0 apart)' % (R[1], R[0]['spread_deg'])
        other = G['axis']
    else:
        a, how = G['axis'], 'from the gyroscope (%.0f %% of its turning about one axis)' % (100 * G['share'])
        other = R[0]['axis'] if R else None
    a = a / np.linalg.norm(a)

    # end A is the end the stick's own +x axis points to whenever x lies within 45 degrees of the bar (x_along; then x
    # is also the largest part of the axis, so this is the rule used before that day, word for word). Otherwise the
    # stick sat across the bar some other way: end A is the end of its largest axis' plus side, as before, and it is
    # not tied to the stick's USB end (no left and right for such a set).
    x_along = abs(float(a[0])) >= X_ALONG
    if (a[0] < 0) if x_along else (a[np.argmax(np.abs(a))] < 0):
        a = -a
    other_deg = ang(a, other) if other is not None else None
    trusted = other_deg is None or other_deg <= AGREE_DEG
    if other_deg is None:
        agree = 'Found one way only (the other needs rests at two angles).'
    elif trusted:
        agree = 'Found two ways that agree within %.0f\u00b0.' % other_deg
    else:
        agree = 'The two ways of finding it disagree by %.0f\u00b0: the tilt is drawn grey, not to be trusted.' % other_deg
    return dict(on_bar='yes', axis=a, how=how, other_deg=other_deg, tilt_trusted=trusted, level_deg=lvl, x_along=x_along,
                words='On a bar: the stick turned about one axis that stayed level (%.0f\u00b0 from level, median), '
                      'which is the bar\'s. %s' % (lvl, agree))


# ------------------------------------------------------------------ the bar's frame, its reps closed on themselves
def frame(d, b):
    """Per reading: tilt (deg, + = the end b points to is higher, smoothed 0.3 s) and the acceleration along up, forward
    and side (m/s^2, gravity out)."""
    U = d['U']
    n = d['n']
    lin = d['acc'][:n] - d['g0'] * U
    tilt = np.degrees(np.arcsin(np.clip(U @ b, -1, 1)))
    s = b[None, :] - (U @ b)[:, None] * U
    s /= np.linalg.norm(s, axis=1)[:, None]
    f = np.cross(U, s)
    # the stick rocking in its band or on its magnet (4 to 6 a second) is not the bar: the tilt smoothed over 0.3 s
    k = max(1, int(0.3 * d['rate']))
    tilt_s = np.convolve(np.pad(tilt, (k // 2, k - 1 - k // 2), mode='edge'), np.ones(k) / k, 'valid')
    return dict(tilt=tilt_s, a_up=np.einsum('ij,ij->i', lin, U), a_side=np.einsum('ij,ij->i', lin, s),
                a_fwd=np.einsum('ij,ij->i', lin, f))


def up_only(d):
    lin = d['acc'][:d['n']] - d['g0'] * d['U']
    z = np.zeros(d['n'])
    return dict(a_up=np.einsum('ij,ij->i', lin, d['U']), a_fwd=z, a_side=z)


def turnarounds(d):
    """Each rep's bottom and top: where its lift's speed last left zero before it and came back to zero after it, and
    the turn-arounds of the lowering before and after (readings)."""
    v = d['v']
    n = len(v)
    eps = d.get('turn_eps', 0.0)
    out = []
    for x in d['reps']:
        a = x['start']
        while a > 0 and v[a - 1] > eps:
            a -= 1
        b = x['end']
        while b < n - 1 and v[b] > eps:
            b += 1
        a0 = a
        while a0 > 0 and 0 < v[a0 - 1] <= eps and (a - a0) < 6 * d['rate']:
            a0 -= 1                                  # (the creep skipped above; none without eps)
        while a0 > 0 and v[a0 - 1] <= 0 and (a - a0) < 6 * d['rate']:
            a0 -= 1
        b1 = b
        while b1 < n - 1 and 0 < v[b1] <= eps and (b1 - b) < 6 * d['rate']:
            b1 += 1
        while b1 < n - 1 and v[b1] <= 0 and (b1 - b) < 6 * d['rate']:
            b1 += 1
        out.append(dict(bottom=int(a), top=int(b), before=int(a0), after=int(b1)))
    return out


def rep_cycles(d, shifted=False):
    """Each rep's whole cycle (readings) cut at turn-arounds (the same point of the movement whatever the tempo).
    Up-first: bottom to next bottom; down-first: top to next top. shifted: cut at the other turn-around (half a rep
    later), for the leftover. A cycle counts only if the bar comes back to within a quarter of its range."""
    ta = turnarounds(d)
    if not ta:
        return []
    down = d['order'] == 'down-first'
    if shifted:
        down = not down
    tops = [t['top'] for t in ta]
    bots = [t['bottom'] for t in ta]
    lim = 2.5 * float(np.median(np.diff(bots))) if len(ta) >= 2 else 0
    out = []
    for j, t in enumerate(ta):
        if down:
            a = tops[j - 1] if j > 0 and tops[j] - tops[j - 1] < lim else t['before']
            b = t['top']
        else:
            a = t['bottom']
            b = bots[j + 1] if j + 1 < len(ta) and bots[j + 1] - bots[j] < lim else t['after']
        h = d['height'][a:b + 1]
        if b - a > 0.4 * d['rate'] and len(h) and abs(h[-1] - h[0]) <= 0.25 * max(np.ptp(h), 1e-6):
            out.append((int(a), int(b)))
    return out


def closed(acc, rate):
    """Speed and position over one whole cycle with the two closures (no net change of speed, no net travel)."""
    dt = 1.0 / rate
    a = acc - acc.mean()
    v = np.cumsum(a) * dt
    v = v - v.mean()
    x = np.cumsum(v) * dt
    return v, x - x[0]


def cycle_paths(d, F, cyc):
    out = []
    for a, b in cyc:
        r = dict(a=a, b=b)
        for k, key in (('x', 'a_fwd'), ('y', 'a_side'), ('z', 'a_up')):
            r[k] = closed(F[key][a:b], d['rate'])[1]
        out.append(r)
    return out


def leftover(d, F):
    """The honest error bar: each stretch of a rep closed twice (cycles cut at bottoms and at tops); the largest
    difference (cm) on the stretches they share, per axis."""
    A_, B_ = rep_cycles(d), rep_cycles(d, shifted=True)
    res = dict(x=[], y=[], z=[])
    for k, key in (('x', 'a_fwd'), ('y', 'a_side'), ('z', 'a_up')):
        PA = [(a, b, closed(F[key][a:b], d['rate'])[1]) for a, b in A_]
        PB = [(a, b, closed(F[key][a:b], d['rate'])[1]) for a, b in B_]
        for a0, b0, p0 in PA:
            for a1, b1, p1 in PB:
                s, e = max(a0, a1), min(b0, b1)
                if e - s < 0.3 * d['rate']:
                    continue
                q0 = p0[s - a0:e - a0] - p0[s - a0]
                q1 = p1[s - a1:e - a1] - p1[s - a1]
                res[k].append(100 * float(np.abs(q0 - q1).max()))
    return res


def rest_tilts(d, b):
    out = []
    for a, e, g in rest_gravity(d, 0.5, hard_only=True):
        out.append((a / d['rate'], e / d['rate'], math.degrees(math.asin(max(-1.0, min(1.0, float(g @ b)))))))
    return out


def cm_over_bar(deg):
    return 100 * BAR_M * math.sin(math.radians(deg))


def trusted(d, p):
    m = [x for x in d['reps'] if p['a'] <= (x['start'] + x['end']) // 2 < p['b']]
    if not m:
        return False
    return abs(float(np.ptp(p['z'])) / max(abs(m[0]['net']), 1e-6) - 1) <= AGREE


def smooth(x, k):
    k = max(1, int(k))
    if k <= 1 or len(x) < 2:
        return np.asarray(x, float)
    return np.convolve(np.pad(x, (k // 2, k - 1 - k // 2), mode='edge'), np.ones(k) / k, 'valid')


def slowest_point(d, t):
    """The sticking point of one lift: where its speed dips lowest between the first drive and the top's slow-down.
    Over the lifting half (bottom to top turn-around), on the speed smoothed 0.1 s: for each moment, the fastest speed
    before it and the fastest after it; the dip there is the smaller of the two less the speed now. The deepest dip
    between 5 % and 95 % of the way up is the slowest point, if it is at least DIP_MIN m/s and DIP_REL of that smaller
    speed; a lift that only speeds up and then slows (no dip) has none. Returns dict(i, cm, pct, v) or None."""
    a, b = t['bottom'], t['top']
    if b - a < 0.3 * d['rate']:
        return None
    h = d['height'][a:b + 1]
    rng = float(h.max() - h[0])
    if rng < 0.05:
        return None
    s = smooth(d['v'][a:b + 1], SMOOTH_S * d['rate'])
    L = np.maximum.accumulate(s)
    R = np.maximum.accumulate(s[::-1])[::-1]
    ref = np.minimum(L, R)
    depth = ref - s
    frac = (h - h[0]) / rng
    ok = (frac > DIP_EDGE) & (frac < 1 - DIP_EDGE)
    if not ok.any():
        return None
    j = int(np.argmax(np.where(ok, depth, -1)))
    if depth[j] < max(DIP_MIN, DIP_REL * ref[j]):
        return None
    return dict(i=a + j, cm=100 * float(h[j] - h[0]), pct=100 * float(frac[j]), v=float(s[j]))


def speed_curve(d, t):
    """Speed (m/s, smoothed 0.1 s) at every CURVE_STEP % of the way up the lifting half, the first time the bar gets
    there; None for a lift with no height to speak of."""
    a, b = t['bottom'], t['top']
    h = d['height'][a:b + 1]
    if len(h) < 3:
        return None
    rng = float(h.max() - h[0])
    if rng < 0.05:
        return None
    s = smooth(d['v'][a:b + 1], SMOOTH_S * d['rate'])
    run = np.maximum.accumulate((h - h[0]) / rng)
    out = []
    for p in range(0, 101, CURVE_STEP):
        j = int(np.searchsorted(run, p / 100.0 - 1e-9))
        out.append(round(float(s[min(j, len(s) - 1)]), 3))
    return out


def moving_part(v, a, b, sign):
    """The moving part of one half (sign +1 up, -1 down) inside readings [a, b): from where its speed passes PAUSE_REL
    of its peak to where it falls back under it (analyze.py's rule for a lift). None if nothing moves there."""
    if b - a < 3:
        return None
    vv = sign * v[a:b]
    pk = int(np.argmax(vv))
    if vv[pk] < 2 * PAUSE_FLOOR:
        return None
    thr = max(PAUSE_FLOOR, PAUSE_REL * float(vv[pk]))
    lo = pk
    while lo > 0 and vv[lo - 1] > thr:
        lo -= 1
    hi = pk
    while hi < len(vv) - 1 and vv[hi + 1] > thr:
        hi += 1
    return a + lo, a + hi + 1


def tempo(d):
    """Per rep, seconds of: lowering, pause at the bottom, pause at the top (the lift's own seconds are analyze.py's),
    and the lowering's stretch (span: readings [a, b), the part whose seconds are "low"; None when not found).
    Down-first: rep k is its lowering, the pause at the bottom, its lift, the pause at the top before the next lowering.
    Up-first: its lift, the pause at the top, its lowering, the pause at the bottom before the next lift. A pause that
    runs into the set's end or across a break (more than 2.5 times the usual gap between lifts) is None (not known)."""
    v, rate, reps = d['v'], d['rate'], d['reps']
    if d['order'] not in ('down-first', 'up-first'):          # which half comes first is not known: no tempo
        return [dict(low=None, pb=None, pt=None, span=None) for _ in reps]
    down = d['order'] == 'down-first'
    st = [x['start'] for x in reps]
    gaps = [reps[k + 1]['start'] - reps[k]['end'] for k in range(len(reps) - 1)]
    lim = 2.5 * float(np.median(gaps)) + rate if gaps else 6 * rate
    lim = min(lim, 8 * rate)
    out = []
    for k, x in enumerate(reps):
        s, e = x['start'], x['end']
        near_prev = k > 0 and s - reps[k - 1]['end'] < lim
        near_next = k + 1 < len(reps) and st[k + 1] - e < lim
        r = dict(low=None, pb=None, pt=None, span=None)
        if down:
            w0 = reps[k - 1]['end'] if near_prev else max(0, s - int(min(lim, 6 * rate)))
            low = moving_part(v, w0, s, -1)
            if low:
                r['low'] = (low[1] - low[0]) / rate
                r['span'] = low
                r['pb'] = max(0.0, (s - low[1]) / rate)
            if near_next:
                nl = moving_part(v, e, st[k + 1], -1)
                if nl:
                    r['pt'] = max(0.0, (nl[0] - e) / rate)
        else:
            w1 = st[k + 1] if near_next else min(len(v), e + int(min(lim, 6 * rate)))
            low = moving_part(v, e, w1, -1)
            if low:
                r['low'] = (low[1] - low[0]) / rate
                r['span'] = low
                r['pt'] = max(0.0, (low[0] - e) / rate)
                if near_next:
                    r['pb'] = max(0.0, (st[k + 1] - low[1]) / rate)
        out.append(r)
    return out


# tempo's (down-first: the one before the lift; up-first: the one after it); its stretch is the one whose seconds are
# "Lowering (s)" (moving_part: the rule that times the lift). Its mean and fastest speed are read off the set's speed
# line as the page has it. Nothing new is judged: it is blank where the calculation that measures the lifts
# (closed.py) does not measure that stretch the same way, by the marks that calculation already sets:
LOW_DOUBT = ('no lift', 'alone', 'set down', 'low start', 'two ways', 'two speeds')
# closed.py's reasons for a doubtful speed that are about the stretch the rep was measured over (and so about the
# lowering in it); its one other reason, 'cover' (the lift's own window), is about the lift only


def _ends_landed(d, cm, k):
    """The lowering of rep k ends where closed.py found the bar meeting something at a rep's bottom (its `landed`: a
    knock, analyze.py's impact, at the bottom mark): down-first, rep k's own bottom; up-first, the next rep's. The
    readings of an impact do not sum true (closed.py, _free and _landed), so where the lowering's moving part ends,
    and its speed near the end, are not known."""
    ld = cm.get('landed') or []
    j = k if d['order'] == 'down-first' else k + 1
    return 0 <= j < len(ld) and bool(ld[j])


def lowering_speeds(d, tp):
    """Per rep (tempo's order): dict(v=mean m/s, pk=fastest m/s, both positive, or None; why=None or the reason it is
    blank). Blank (never 0) where tempo found no lowering; where the height is not closed.py's (its marks are not
    there to say which stretches are sound); where any reading of the lowering lies outside closed.py's reps, which
    are closed on themselves (it starts out of the set-up, runs into the put-down or the rest after the set, crosses a
    pause between runs, or belongs to a lift between two rests: stretches closed on speed alone, with a set-down's
    impact in some); where it ends in an impact (_ends_landed: the bar landing on the floor or a pin); or where its
    rep's own speed is doubtful for a reason about the stretch it was measured over (LOW_DOUBT)."""
    v, n = d['v'], len(d['v'])
    cm = d.get('closed_marks')
    mask = None
    if cm:
        mask = np.zeros(n, bool)
        for a, b, kind in cm['parts']:
            if kind == 'rep' and b > a:
                mask[max(0, int(a)):min(n, int(b))] = True
    out = []
    for k, t in enumerate(tp):
        sp = t.get('span')
        why = None
        if not sp:
            why = 'no lowering'
        elif cm is None:
            why = 'height not closed'
        elif not mask[sp[0]:sp[1]].all():
            why = 'outside the reps'
        elif _ends_landed(d, cm, k):
            why = 'ends in an impact'
        else:
            bad = [w for w in (cm['doubt'][k] if k < len(cm['doubt']) else ['no lift']) if w in LOW_DOUBT]
            if bad:
                why = 'rep doubtful: ' + ', '.join(bad)
        if why:
            out.append(dict(v=None, pk=None, why=why))
            continue
        dn = -np.asarray(v[sp[0]:sp[1]], float)
        out.append(dict(v=float(dn.mean()), pk=float(dn.max()), why=None))
    return out


def descent_profile(speed, rate):
    """Positive downward speeds in the timed eccentric window, at the recording rate.

    Integrate each sample over its interval. Locate the peak at its interval's midpoint
    so reversing the trace swaps the two distances. A plateau or two similar peaks
    can make the fastest point unstable even when the overall travel is useful.
    """
    v = np.asarray(speed, float)
    if len(v) < 3 or not np.all(np.isfinite(v) & (v > 0)) or not np.isfinite(rate) or rate <= 0:
        return dict(low_note='Invalid descent samples')
    cm = v * (100 / rate)
    total = float(cm.sum())
    at = np.cumsum(cm) - cm / 2
    peak = int(np.argmax(v))
    result = dict(low_cm=total)
    # Conservative ambiguity check, not a physiological threshold. Withhold both
    # location fields when near-maximal samples span over a fifth of the descent.
    if np.ptp(at[v >= 0.98 * v[peak]]) > 0.20 * total:
        return dict(result, low_note='Peak location unclear')
    return dict(result, low_pct=float(100 * at[peak] / total), low_after=float(total - at[peak]))


def eccentric_detail(d, rep, timing, speed, unavailable=None):
    """Extra coach fields. Reuse the existing phase and all its exclusions."""
    if unavailable:
        return dict(low_note=unavailable)
    if rep['partial']:
        return dict(low_note='Partial rep')
    if d['order'] not in ('down-first', 'up-first'):
        return dict(low_note='Unknown phase order')
    if speed['why']:
        reasons = {'outside the reps': 'Outside verified cycles',
                   'height not closed': 'Unverified motion trace',
                   'no lowering': 'No descent found',
                   'ends in an impact': 'Impact near turnaround'}
        return dict(low_note=reasons.get(speed['why'], 'Uncertain rep motion'))
    a, b = timing['span']
    profile = descent_profile(-np.asarray(d['v'][a:b]), d['rate'])
    if 'low_cm' in profile:
        profile['low_start'] = a / d['rate']
    return profile


def spin_angle(d, b):
    """The bar's turning about its own axis (degrees, summed from the gyroscope's turning about the bar's axis)."""
    w = d['gyr'][:d['n']] @ b
    return np.degrees(np.cumsum(w) / d['rate'])


def r2(x, nd):
    return None if x is None else round(float(x), nd)


# what goes into the Reps tab (one source with the page; blank = not known). Header -> (rep key, digits)

# Replay 18 adds the timed travel, peak location and availability note after those speeds.

# pauses are named by the half they follow ("after eccentric" = the old "at bottom"); stick-server/sheet.py RENAMED maps
# the old headers for a sheet not yet renamed
REP_CELLS = [('Eccentric (s)', 'low', 2), ('Pause after eccentric (s)', 'pb', 2), ('Pause after concentric (s)', 'pt', 2),
             ('Slowest point (% up)', 'st_pct', 0), ('Slowest speed (m/s)', 'st_v', 2),
             ('Tilt change (deg)', 'tilt_cell', 1), ('Forward-back (cm)', 'fwd_cm', 0),
             ('Eccentric speed (m/s)', 'low_v', 2), ('Eccentric peak speed (m/s)', 'low_pk', 2),
             ('Eccentric starts at (s)', 'low_start', 2), ('Eccentric travel (cm)', 'low_cm', 1),
             ('Eccentric peak at (% travel)', 'low_pct', 0), ('Travel after eccentric peak (cm)', 'low_after', 1),
             ('Eccentric speed note', 'low_note', None)]


def rep_cells(o):
    """{rep number (str): {header: value or ''}} for the Reps tab, from the page's own data."""
    out = {}
    for r in o['reps']:
        c = {}
        for hdr, key, nd in REP_CELLS:
            val = r.get(key)
            if key == 'tilt_cell':
                val = r.get('tilt_change') if o['on_bar'] == 'yes' and o['tilt_trusted'] else None
            if key in ('st_pct', 'st_v'):
                val = (r.get('st') or {}).get(key[3:])
            if val is None:
                c[hdr] = ''
            elif nd is None:
                c[hdr] = val
            else:
                c[hdr] = int(round(val)) if nd == 0 else round(float(val), nd)
        out[str(r['no'])] = c
    return out


# ------------------------------------------------------------------ everything the page draws
def build(d, phase_limit=None):
    """The page's data (plain lists and numbers, JSON-ready) from analyse()'s result."""
    rate, n = d['rate'], d['n']
    end = used_end(d)
    idx = np.arange(0, end, rate / FS).astype(int)
    B = bar_axis(d)
    on_bar = B['on_bar'] == 'yes'
    b = B['axis']
    out = dict(fs=FS, t=[round(i / rate, 3) for i in idx], on_bar=B['on_bar'], bar_words=B['words'],
               tilt_trusted=bool(B['tilt_trusted']), axis_how=B['how'],
               other_deg=None if B['other_deg'] is None else round(B['other_deg'], 1),
               level_deg=None if B['level_deg'] is None else round(B['level_deg'], 1), order=d['order'],
               height=[round(100 * float(d['height'][i]), 1) for i in idx],
               speed=[round(float(d['v'][i]), 3) for i in idx], trust=d['trust'], bar_m=BAR_M,
               fell_at=round(d['fall']['i'] / rate, 1) if d['fall'] else None, seconds=round(n / rate, 1),
               runs=[int(x) for x in d['runs']])
    F = frame(d, b) if on_bar else up_only(d)
    if on_bar:
        out['tilt'] = [round(float(F['tilt'][i]), 2) for i in idx]
        out['rest_tilt'] = [round(t, 2) for *_, t in rest_tilts(d, b)]
    cyc = rep_cycles(d)
    P = cycle_paths(d, F, cyc) if cyc else []
    LO = leftover(d, F) if cyc else dict(x=[], y=[], z=[])
    out['leftover_cm'] = {a: (round(float(np.median(v)), 1) if v else None) for a, v in LO.items()}
    fwd = np.full(n, np.nan)
    side = np.full(n, np.nan)
    up = np.full(n, np.nan)
    cyc_of = np.full(n, -1)
    ok_c = []
    for j, p in enumerate(P):
        ok = trusted(d, p)
        ok_c.append(ok)
        a, bb = p['a'], p['b']
        cyc_of[a:bb] = j
        if not ok:
            continue
        up[a:bb] = p['z'] + np.linspace(d['height'][a], d['height'][bb - 1], bb - a)
        if on_bar:
            fwd[a:bb] = p['x']
            side[a:bb] = p['y']

    def q(x, i):
        return None if i >= n or not np.isfinite(x[i]) else round(100 * float(x[i]), 1)
    out['fwd'] = [q(fwd, i) for i in idx]
    out['side'] = [q(side, i) for i in idx]
    out['up'] = [q(up, i) for i in idx]
    out['cyc'] = [int(cyc_of[i]) for i in idx]
    reps = []
    ta = turnarounds(d)
    tp = tempo(d)
    lw = lowering_speeds(d, tp)
    spin = spin_angle(d, b) if on_bar else None
    for xi, x in enumerate(d['reps']):
        if x['start'] >= end:
            continue
        mid = (x['start'] + x['end']) // 2
        j = int(cyc_of[mid]) if 0 <= mid < n else -1

        # stick used and a rep the sheet names as past it never sits exactly on the line (mean is shown, to 0.01)
        r = dict(no=len(reps) + 1, start=round(x['start'] / rate, 2), end=round(x['end'] / rate, 2),
                 mean=round(x['mean'], 2), m4=round(x['mean'], 4), peak=round(x['peak'], 2),
                 range_cm=round(100 * abs(x['net']), 1),
                 seconds=round(x['seconds'], 2), partial=x['partial'], speed_sure=x['speed_sure'], cycle=j)
        if j >= 0:
            p = P[j]
            r.update(c0=round(p['a'] / rate, 2), c1=round(p['b'] / rate, 2), trusted=ok_c[j])
            if ok_c[j] and on_bar:
                r.update(fwd_cm=round(100 * float(np.ptp(p['x'])), 1), side_cm=round(100 * float(np.ptp(p['y'])), 1))
            if on_bar:
                tl = F['tilt'][p['a']:p['b']]
                r.update(tilt_mean=round(float(tl.mean()), 1), tilt_change=round(float(np.ptp(tl)), 1),
                         tilt_cm=round(cm_over_bar(float(np.ptp(tl))), 1))
        # (second pass) tempo, the slowest point, speed against height, tilt and spin across the rep
        r.update(low=r2(tp[xi]['low'], 2), pb=r2(tp[xi]['pb'], 2), pt=r2(tp[xi]['pt'], 2))

        r.update(low_v=r2(lw[xi]['v'], 2), low_pk=r2(lw[xi]['pk'], 2), low_why=lw[xi]['why'])
        r.update(eccentric_detail(d, x, tp[xi], lw[xi], phase_limit))
        sp = slowest_point(d, ta[xi])
        if sp and sp['i'] < end:
            r['st'] = dict(t=round(sp['i'] / rate, 2), cm=round(sp['cm'], 1), pct=round(sp['pct']), v=round(sp['v'], 2))
        cv = speed_curve(d, ta[xi])
        if cv:
            r['vh'] = cv
        if on_bar:
            if j >= 0:
                w0, w1 = P[j]['a'], P[j]['b']
            else:
                w0 = max(0, int(x['start'] - 0.3 * rate))
                w1 = int(x['end'] + (x['end'] - x['start']) + 0.3 * rate)
            w1 = min(w1, end - 1)
            if w1 - w0 > 0.3 * rate:
                ii = np.linspace(w0, w1, LINE_PTS).round().astype(int)
                r['ln'] = dict(t0=round(w0 / rate, 2), t1=round(w1 / rate, 2),
                               tilt=[round(float(F['tilt'][k]), 2) for k in ii],
                               spin=[round(float(spin[k] - spin[w0]), 1) for k in ii])
        reps.append(r)
    out['reps'] = reps
    return out
