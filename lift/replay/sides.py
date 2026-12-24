def split(lifts, runs):
    """The lifts (time order) cut into the runs' sizes; None when the sizes do not add up to the lifts."""
    runs = [int(x) for x in (runs or [])]
    if len(runs) < 2 or any(x < 1 for x in runs) or sum(runs) != len(lifts or []):
        return None
    out, k = [], 0
    for n in runs:
        out.append(list(lifts[k:k + n]))
        k += n
    return out


def _side(ls):
    full = [x for x in ls if not x.get('partial') and x.get('mean') is not None]
    if not full:
        return dict(lifts=ls, full=[], best=None, best_no=None, last=None, last_no=None, loss=None, best_lift=None,
                    last_lift=None)
    b = max(full, key=lambda x: x['mean'])            # the fastest full rep of the side, doubtful or not
    last = full[-1]
    loss = max(0.0, 1 - last['mean'] / b['mean']) if b['mean'] else None
    return dict(lifts=ls, full=full, best=b['mean'], best_no=b['no'], last=last['mean'], last_no=last['no'], loss=loss,
                best_lift=b, last_lift=last)


def cells(lifts, runs):
    """The set's speed cells with the sides kept apart, or None (the runs do not fit the lifts):
    best (and best_no, best_lift): the fastest full rep of either side;
    slowed_side (0-based): the side whose own slowdown (its last rep against its own best) is the larger;
    loss: that slowdown (0..1); last (and last_no, last_lift): the last rep of that side;
    side_best (and side_best_lift): that side's own best; sides: each side's own figures; side_of: {rep no: side 1..}."""
    parts = split(lifts, runs)
    if parts is None:
        return None
    sides = [_side(p) for p in parts]
    full = [x for s in sides for x in s['full']]
    if not full:
        return dict(best=None, best_no=None, best_lift=None, slowed_side=None, loss=None, last=None, last_no=None,
                    last_lift=None, side_best=None, side_best_lift=None, sides=sides,
                    side_of={x['no']: i + 1 for i, p in enumerate(parts) for x in p})
    b = max(full, key=lambda x: x['mean'])
    k = None
    for i, s in enumerate(sides):
        if s['loss'] is not None and (k is None or s['loss'] > sides[k]['loss']):
            k = i
    s = sides[k] if k is not None else None
    return dict(best=b['mean'], best_no=b['no'], best_lift=b, slowed_side=k,
                loss=s['loss'] if s else None, last=s['last'] if s else None, last_no=s['last_no'] if s else None,
                last_lift=s['last_lift'] if s else None, side_best=s['best'] if s else None,
                side_best_lift=s['best_lift'] if s else None, sides=sides,
                side_of={x['no']: i + 1 for i, p in enumerate(parts) for x in p})


def breaks_agree(lifts, runs, rate=1.0):
    """The one honesty check: the len(runs)-1 longest pauses between consecutive reps (a lift's start less the lift
    before it's end) are exactly where the runs put the change of side. True when they are (or nothing can be said)."""
    parts = split(lifts, runs)
    if parts is None or len(lifts) < 2:
        return True
    gaps = [(float(b['start']) - float(a['end'])) / rate for a, b in zip(lifts[:-1], lifts[1:])]
    cut, k = set(), 0
    for n in [len(p) for p in parts][:-1]:
        k += n
        cut.add(k - 1)                     # the pause after the k-th lift (0-based index k-1)
    longest = sorted(range(len(gaps)), key=lambda i: -gaps[i])[:len(cut)]
    return set(longest) == cut
