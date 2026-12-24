import math
import statistics as st

STOOD_MAX = 3          # "What stood out" keeps the two or three most important lines


def _f(x):
    try:
        return float(str(x).strip().rstrip('%'))
    except (TypeError, ValueError):
        return None


def _pct(x):
    return '%d %%' % round(x)


def _list(nos):
    nos = [str(n) for n in nos]
    return nos[0] if len(nos) == 1 else ', '.join(nos[:-1]) + ' and ' + nos[-1]


def _F(group, text, short, key):
    return dict(group=group, text=text, short=short, key=key)


def findings(D, lab):
    """Every finding of the set, in priority order: [dict(group, text, short, key)]."""
    out = []
    reps = D.get('reps') or []
    full = [r for r in reps if not r['partial']]
    bar = D.get('on_bar') == 'yes'
    slowed, limit, past = _f(lab.get('slowed')), _f(lab.get('limit')), _f(lab.get('past'))
    if limit is not None and not 0 < limit < 100:
        limit = None

    # 1. slowdown
    if slowed is not None:
        if limit and past:
            out.append(_F('fatigue', 'Passed your %s slowdown mark at rep %d; the last rep ended %s slower than your '
                          'best.' % (_pct(limit), past, _pct(slowed)),
                          'Past the mark from rep %d; %s slower by the end.' % (past, _pct(slowed)), 'slowdown'))
        elif limit:
            out.append(_F('fatigue', 'Stayed within your %s slowdown mark; the last rep ended %s slower than your '
                          'best.' % (_pct(limit), _pct(slowed)),
                          'Within the mark; %s slower by the end.' % _pct(slowed), 'slowdown'))
        elif slowed < 10:
            out.append(_F('fatigue', 'Speed held: the last rep was %s slower than the best.' % _pct(slowed),
                          'Speed held (%s).' % _pct(slowed), 'slowdown'))
        else:
            out.append(_F('fatigue', 'Slowed %s from your best rep to the last.' % _pct(slowed),
                          'Slowed %s by the end.' % _pct(slowed), 'slowdown'))

    # 2. runs (e.g. 7 + 7 for a lift done one side at a time)
    runs = D.get('runs') or []
    sides = bool(D.get('sides'))
    if len(runs) > 1 and sum(runs) == len(reps):
        parts, k = [], 0
        for n in runs:
            seg = [r for r in reps[k:k + n] if not r['partial']]
            k += n
            # a side's best is its fastest full rep, doubtful or not (as the sheet's row works it out)
            sure = seg if sides else ([r for r in seg if r['speed_sure']] or seg)
            if len(seg) < 2:
                parts = None
                break
            b, l_ = max(r['mean'] for r in sure), seg[-1]['mean']
            parts.append((b, l_, 100 * (b - l_) / b if b > 0 else 0))
        if parts and sides:
            words = ['side %d slowed %s (%.2f to %.2f m/s)' % (i + 1, _pct(p[2]), p[0], p[1]) for i, p in enumerate(parts)]
            out.append(_F('fatigue', 'Done one side at a time (%s): %s.' % (' + '.join(map(str, runs)), ', '.join(words)),
                          'Sides slowed %s.' % _list([_pct(p[2]) for p in parts]), 'runs'))
        elif parts:
            words = ['the %s slowed %s (%.2f to %.2f m/s)' % (o, _pct(p[2]), p[0], p[1])
                     for o, p in zip(('first', 'second', 'third', 'fourth'), parts)]
            out.append(_F('fatigue', '%s runs of %s: %s.' % ({2: 'Two', 3: 'Three'}.get(len(runs), str(len(runs))),
                                                            ' + '.join(map(str, runs)), ', '.join(words)),
                          'Runs of %s slowed %s.' % (' + '.join(map(str, runs)), _list([_pct(p[2]) for p in parts])),
                          'runs'))

    # 3. slow spot (a "sticking point")
    spots = [(i, r) for i, r in enumerate(full) if r.get('st') and r['speed_sure']]
    if spots:
        pcts = [r['st']['pct'] for _, r in spots]
        nos = [r['no'] for _, r in spots]
        if len(spots) >= 3 and max(pcts) - min(pcts) <= 25:
            out.append(_F('sticking', 'A slow spot showed up at about the same height on reps %s, about %d %% of the '
                          'way up.' % (_list(nos), round(st.median(pcts))),
                          'About %d %% of the way up, on reps %s.' % (round(st.median(pcts)), _list(nos)), 'spot'))
        elif len(spots) >= 2 and all(i >= len(full) / 2 for i, _ in spots):
            out.append(_F('sticking', 'From rep %d on, the lift slowed and sped up again partway up (at %d to %d %% of '
                          'the way up).' % (nos[0], min(pcts), max(pcts)),
                          'Only late in the set (from rep %d), and not at one height.' % nos[0], 'spot'))
        elif spots[-1][0] == len(full) - 1:
            r = spots[-1][1]
            out.append(_F('sticking', 'The last rep slowed and sped up again about %d %% of the way up (%.2f m/s '
                          'there).' % (r['st']['pct'], r['st']['v']),
                          'Only on the last rep, about %d %% of the way up.' % r['st']['pct'], 'spot'))

    # 4. the bar's path swinging further on the last rep
    if bar:
        fw = [r.get('fwd_cm') for r in full]
        if len(fw) >= 4 and all(x is not None for x in fw):
            m = st.median(fw[:-1])
            if fw[-1] >= 1.5 * m and fw[-1] - m >= 3:
                out.append(_F('path', 'The last rep\'s bar path swung further: %d cm forward-and-back, against about '
                              '%d cm before.' % (round(fw[-1]), round(m)),
                              'The last rep swung further (%d against %d cm).' % (round(fw[-1]), round(m)), 'swing'))

    # 5. how level the bar stayed
    if bar and D.get('tilt_trusted'):
        mx, at = 0.0, None
        for r in full:
            ln = r.get('ln')
            if ln:
                t = max(abs(x) for x in ln['tilt'])
                if t > mx:
                    mx, at = t, r['no']
        if at is not None:
            cm = 100 * D['bar_m'] * math.sin(math.radians(mx))
            if mx <= 3:
                out.append(_F('path', 'The bar stayed within %.1f° of level in every rep (at most about %.0f cm '
                              'between its ends).' % (mx, cm), 'Level within %.1f° in every rep.' % mx, 'level'))
            else:
                out.append(_F('path', 'The bar tilted up to %.1f° from level (rep %d; about %.0f cm between its ends): '
                              'worth a look in the front view.' % (mx, at, cm),
                              'Tilted up to %.1f° (rep %d).' % (mx, at), 'level'))

    # 6. travel: reps that went noticeably further or less far than the others
    rg = [r['range_cm'] for r in full]
    if len(rg) >= 3:
        m = st.median(rg)
        odd = [r for r in full if abs(r['range_cm'] - m) > 0.12 * m]
        if odd:
            r = max(odd, key=lambda r: abs(r['range_cm'] - m))
            more = r['range_cm'] > m
            out.append(_F('path', 'Rep %d travelled %s: %d cm, against about %d cm for the others%s.'
                          % (r['no'], 'further' if more else 'less', round(r['range_cm']), round(m),
                             '' if len(odd) == 1 else ' (%d reps were off by more than an eighth)' % len(odd)),
                          'Rep %d travelled %s (%d against %d cm).' % (r['no'], 'further' if more else 'less',
                                                                       round(r['range_cm']), round(m)), 'travel'))
        elif len(out) < 2:
            out.append(_F('path', 'Every rep travelled about the same distance (%d to %d cm).'
                          % (round(min(rg)), round(max(rg))), 'Every rep travelled about the same distance.',
                          'travel'))

    if len(out) == 1 and slowed is not None and slowed < 10:
        out.append(_F('path', 'Nothing else stood out: the reps looked alike.', 'The reps looked alike.', 'alike'))
    return out


def lines(D, lab, max_lines=STOOD_MAX):
    """'What stood out': [(sentence, group)], the most important first; one line when nothing stood out."""
    out = [(x['text'], x['group']) for x in findings(D, lab)]
    if not out:
        out.append(('Nothing stood out in this set\'s numbers.', 'path'))
    return out[:max_lines]


def _best_last(D):
    reps = D.get('reps') or []
    if D.get('sides'):

        # whose own slowdown is the larger
        from . import sides as SD
        sc = SD.cells(reps, D['sides'])
        if sc and sc['best_lift'] is not None:
            return sc['best_lift'], sc['last_lift']
    full = [k for k, r in enumerate(reps) if not r['partial']]
    sure = [k for k in full if reps[k]['speed_sure']] or full
    if not full:
        return None, None
    best = max(sure, key=lambda k: (reps[k].get('m4') or reps[k]['mean'], -k))
    return reps[best], reps[full[-1]]


def answers(D, lab):
    """{group: the answer line under its heading} for every group of the page: its findings in their short form (the
    long form is "What stood out"'s), so the page does not say one thing twice at length."""
    said = {}
    for x in findings(D, lab):
        said.setdefault(x['group'], []).append(x['short'])
    reps = D.get('reps') or []
    full = [r for r in reps if not r['partial']]
    bar = D.get('on_bar') == 'yes'
    a = {}
    a['fatigue'] = ' '.join(said.get('fatigue', [])) or (
        'Not known: no reps were counted.' if not full else 'No slowdown figure for this set.')
    if 'sticking' in said:
        a['sticking'] = ' '.join(said['sticking'])
    elif not full:
        a['sticking'] = 'Not known: no reps were counted.'
    else:
        one = [r['no'] for r in full if r.get('st') and r['speed_sure']]
        a['sticking'] = ('None that repeats: a slow spot on rep %s only.' % _list(one) if one else
                         'None: every lift sped up and slowed only for the top.')
    p = said.get('path', [])
    if not bar:
        a['path'] = ' '.join(['Not on a bar: only the height is known.'] + [x for x in p])
    else:
        a['path'] = ' '.join(p) or ('Not known: no reps were counted.' if not full else
                                    'Nothing stood out in the path.')
    b, l_ = _best_last(D)
    if b is None:
        a['reps'] = 'No reps were counted.'
    elif b is l_:
        a['reps'] = 'Best and last: rep %d, %.2f m/s.' % (b['no'], b['mean'])
    else:
        a['reps'] = 'Best: rep %d, %.2f m/s. Last: rep %d, %.2f m/s.' % (b['no'], b['mean'], l_['no'], l_['mean'])
    return a
