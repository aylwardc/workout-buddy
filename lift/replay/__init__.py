import json
import os
import re
import time

import numpy as np

from . import data as D
from . import naming as E
from . import page as P
from . import sets as S
from . import sides as SD

CAL = os.path.join(D.LIFT, 'calibration.json')


def file_label(path):
    try:
        import learn
        return learn.file_label(path) or ''
    except Exception:  # noqa: BLE001
        return ''


def _same(a, b, nd=None):
    if b is None or str(b).strip() == '':
        return True                       # the row says nothing: nothing to disagree with
    try:
        if nd is None:
            return int(float(a)) == int(float(b))
        return a is not None and round(float(a), nd) == round(float(b), nd)
    except (TypeError, ValueError):
        return False


def matches(d, lab):
    """Does analyse()'s result count the set as the row does (reps, partial reps, best speed to the cent)?"""
    if not lab or str(lab.get('reps', '')).strip() == '':
        return True
    return (_same(d['full'], lab.get('reps')) and _same(d['partials'], lab.get('partials'))
            and (d['best'] is None and str(lab.get('best') or '').strip() == '' or _same(d['best'], lab.get('best'), 2)))


# no count ("no count yet", Reps blank): the maths' own count is never the set's count and never shown on the page. A
# row written before then may carry the maths' count in Reps and "Counted by" ("general maths", "the plan; the maths
# counted 6"): it is read for the matching, never shown. The page draws the height closed over the row's count
# (closed.py) when the movement shows it clearly; with no count, over the reps the maths' reading finds (as the sheet).
def count_source(cb):
    cb = str(cb or '')
    if 'you said' in cb:
        return 'said'
    if re.search(r'(^|: )the plan\b', cb):
        return 'plan'
    return 'none'


def shown_count(lab):
    """The row's count as a person may see it: its Reps when it was said or is the plan's, else '' (no count yet)."""
    reps = str(lab.get('reps') if lab.get('reps') is not None else '').strip()
    if str(lab.get('actual') or '').strip() or count_source(lab.get('counted_by')) in ('said', 'plan'):
        return reps
    return ''


def maths_count(lab):


    if isinstance(lab.get('_maths'), int) and not isinstance(lab.get('_maths'), bool):
        return lab['_maths']
    m = re.search(r'the maths counted (\d+)', str(lab.get('counted_by') or ''))
    if m:
        return int(m.group(1))
    try:
        return int(float(str(lab.get('reps')).strip()))
    except (TypeError, ValueError):
        return None


def closed_works(c, n):
    """closed.line's result can be drawn for the count n: found, n reps, each with a speed and a travel."""
    return bool(n and isinstance(c, dict) and not c.get('why') and len(c.get('lifts') or []) == n and
                all(x.get('mean') is not None and x.get('net') is not None for x in c['lifts']))


def row_sides(lab):


    s = lab.get('sides') if isinstance(lab, dict) else None
    try:
        s = [int(x) for x in s] if s else None
    except (TypeError, ValueError):
        return None
    return s if s and len(s) > 1 and all(x >= 1 for x in s) else None


def a_side(runs):
    return '%d a side' % runs[0] if len(runs) == 2 and runs[0] == runs[1] else '+'.join(map(str, runs))


def count_words(lab, n):
    src = count_source(lab.get('counted_by'))
    if not shown_count(lab):
        return ('this set has no count yet, so it is drawn over the reps the maths\' reading finds, and its speeds are '
                'doubtful until a count is given')
    sides = row_sides(lab)
    cnt = ('%s (%d reps, one side at a time)' % (a_side(sides), n)) if sides and sum(sides) == n else '%d' % n
    if str(lab.get('actual') or '').strip() or src == 'said':
        return 'the count of %s is what you said' % cnt
    return 'the count of %s is the plan\'s, taken as done because no other count was given' % cnt


def count_from(lab):

    n = shown_count(lab)
    if not n:
        return 'This set has no count yet: give one on the Today page or to your coach.'
    if str(lab.get('actual') or '').strip() or count_source(lab.get('counted_by')) == 'said':
        return 'The count, %s, is what you said.' % (str(lab.get('actual') or '').strip() or n)
    return 'The count, %s, is the plan\'s, taken as done because no other count was given.' % n


# as 'starts', and 'concentric' when the concentric moves the stick down): it REPLACES the order data.py finds from the
# movement for every set of the exercise. It decides which eccentric goes with which rep (eccentric first: the one
# before its concentric; concentric first: the one after); which lifts are the reps, and how many, do not change. Where
# the movement has no eccentric in that place the cells stay blank (data.tempo finds none there); never the guess.
def stated_order(lab):
    """'down-first' | 'up-first' (which way the STICK moves first) from the stated facts, or None (not stated)."""
    st = (lab or {}).get('starts') if isinstance(lab, dict) else None
    if st not in ('eccentric', 'concentric'):
        return None
    conc = 'down' if lab.get('concentric') == 'down' else 'up'
    first = conc if st == 'concentric' else ('down' if conc == 'up' else 'up')
    return first + '-first'


def closed_cells(c, sides):
    """(best, last) the row was given from closed.line's result: side by side for a set done one side at a time
    (lift/replay/sides.py, the same arithmetic as the sheet), else the set's own."""
    sc = SD.cells(c.get('lifts') or [], sides) if sides else None
    if sc:
        return sc['best'], sc['last']
    return c.get('best'), c.get('last')


def maths_line(d, keep_hz=12.5):
    """The general maths' own height (cm) at keep_hz and its reps, for the page of every set's height."""
    rate = d['rate']
    k = max(1, int(round(rate / keep_hz)))
    end = d['fall']['i'] if d.get('fall') else d['n']
    return dict(fs=round(rate / k, 4), cm=[round(100 * float(x), 1) for x in d['height'][:end:k]],
                reps=[[round(x['start'] / rate, 2), round(x['end'] / rate, 2), bool(x['partial'])] for x in d['reps']],
                full=d['full'])


def with_closed(d, c, n, sides=None):


    N = d['n']

    def fit(x):
        x = np.asarray(x, float)
        if len(x) >= N:
            return x[:N]
        return np.concatenate([x, np.full(N - len(x), x[-1] if len(x) else 0.0)])
    rate = d['rate']
    reps = [dict(start=int(x['start']), end=int(x['end']), mean=float(x['mean']), peak=float(x['peak'] or x['mean']),
                 net=float(x['net']), partial=False, seconds=float(x['secs'] or (x['end'] - x['start']) / rate),
                 speed_sure=bool(x['speed_sure'])) for x in c['lifts']]
    sc = SD.cells(c['lifts'], sides) if sides else None

    # which stretches are its reps closed on themselves, and why each rep's speed is doubtful, if it is
    marks = dict(parts=list(c.get('_parts') or []), doubt=[list(x.get('doubt') or []) for x in c.get('reps') or []],
                 landed=[bool(x.get('landed')) for x in c.get('reps') or []])
    if sc:
        return dict(d, height=fit(c['_h']), v=fit(c['_v']), reps=reps, full=n, partials=0, best=sc['best'],
                    last=sc['last'], loss=sc['loss'], runs=list(sides), turn_eps=0.02, closed_marks=marks)
    return dict(d, height=fit(c['_h']), v=fit(c['_v']), reps=reps, full=n, partials=0, best=c.get('best'),
                last=c.get('last'), loss=c.get('loss'), runs=[], turn_eps=0.02,   # closed.lift_of's own floor
                closed_marks=marks)


def candidates(path, exercises=(), try_cal=False):
    seen = []
    for ex in list(exercises) + [file_label(path), None]:
        ex = (ex or '').strip() or None
        if ex not in seen:
            seen.append(ex)
    cals = [None]
    if try_cal and os.path.exists(CAL):
        import liftcal
        cals.append(liftcal.load(CAL))
    return [(ex, c) for c in cals for ex in seen]


def _write(path, text):
    tmp = path + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        os.umask(old)


def make(path, out_dir, labels=None, exercises=(), try_cal=False):
    """The replay of one recording. Returns dict(ok, recording, html, bytes, seconds, reps, matched, ...) or
    dict(ok=False, why=...) (no file written) for a recording that cannot be replayed."""
    t0 = time.time()
    lab = dict(labels or {})
    rec = os.path.splitext(os.path.basename(path))[0]
    chosen, first = None, None
    tried = 0
    try:

        # for that count: a reading agrees with the row when the maths counts as the row says the maths counted, and
        # its best speed (closed.py's when that worked for the row's count, else the maths', with partial reps) is
        # the row's to the cent.
        from . import closed as C
        mc = maths_count(lab)
        lab_n = {'reps': mc if mc is not None else lab.get('reps')}
        try:
            n_row = int(float(str(lab.get('reps')).strip()))
        except (TypeError, ValueError):
            n_row = None
        c = None
        for ex, cal in candidates(path, exercises, try_cal):
            d = D.analyse(path, ex, cal)
            tried += 1
            if not matches(d, lab_n):
                if first is None:
                    first = (d, ex, cal, None)
                continue
            n_ = n_row if n_row is not None else d['full']
            c_ = C.line(path, n_, pre=d['pre']) if n_ else dict(why='no reps to look for')
            if first is None or first[3] is None:
                first = (d, ex, cal, c_)
            cb_, cl_ = closed_cells(c_, row_sides(lab)) if closed_works(c_, n_) else (None, None)
            if (_same(cb_, lab.get('best'), 2) and _same(cl_, lab.get('last'), 2) if closed_works(c_, n_) else matches(d, dict(lab, **lab_n))):
                chosen = (d, ex, cal, c_)
                break
        if first is None:
            return dict(ok=False, recording=rec, why='nothing to analyse')
        matched = chosen is not None
        d, ex, cal, c = chosen or first
        n = n_row if n_row is not None else d['full']
        if c is None:
            c = C.line(path, n, pre=d['pre']) if n else dict(why='no reps to look for')
        used = closed_works(c, n)
        maths = maths_line(d)
        sides = row_sides(lab)
        if not (used and sides and sum(sides) == n):
            sides = None
        if used:
            d = with_closed(d, c, n, sides)
        found = d.get('order')
        so = stated_order(lab)
        if so:
            d = dict(d, order=so)
        # A downward-moving handle can be the concentric. Until both
        # orientations are measured, never assign its descent to the eccentric.
        phase_limit = ('Concentric moves down' if lab.get('concentric') == 'down' else
                       'No count yet' if not shown_count(lab) else None)
        o = D.build(d, phase_limit=phase_limit)
        o['order_stated'] = bool(so)
        o['order_found'] = found if found in ('down-first', 'up-first') else None
        o['sides'] = sides or []

        # ends.py is set and the set carries a USB end; otherwise nothing is added and the page is as before
        en = E.names(lab, o, lambda: D.bar_axis(d))
        if en:
            o['ends'] = en
    except D.NotARecording as e:
        return dict(ok=False, recording=rec, why=str(e))
    shown = shown_count(lab)
    if used:
        o['height_how'] = ('Height: worked out so that each rep starts and ends at the same speed and the bar ends where '
                           'it began; %s.' % count_words(lab, n))
        o['height_closed'] = True
    else:

        o['height_how'] = ('Height: the maths\' own line, because %s.' % (
            'the movement does not show %s rep%s clearly' % (shown, '' if shown == '1' else 's') if shown else
            'this set has no count yet; its speeds are doubtful until a count is given')
            if n else 'Height: the maths\' own line (no reps).')
        o['height_closed'] = False
    if not matched:

        lab['_mismatch'] = ('The movement does not show this set\'s count clearly: the reps drawn here are the maths\' '
                            'own reading, not the sheet\'s rep rows, and their speeds are doubtful. A count given on the '
                            'Today page or to your coach makes them agree.' if shown else
                            'This set has no count yet: the reps drawn here are the maths\' own reading, and their '
                            'speeds are doubtful until a count is given on the Today page or to your coach.')
    elif not used and n != d['full']:
        matched = False        # the page's reps are the maths' and not the row's: no rep cells for the row
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    os.chmod(out_dir, 0o700)
    try:
        old_key = S.group_key(json.load(open(os.path.join(out_dir, rec + '.json'))).get('labels'))
    except (OSError, ValueError, AttributeError):
        old_key = None
    text = P.render(o, dict(lab, reps=shown))
    hp = os.path.join(out_dir, rec + '.html')
    _write(hp, text)
    secs = round(time.time() - t0, 2)
    summary = dict(recording=rec, made_at=round(time.time()), page_version=P.VERSION, seconds_to_make=secs,
                   bytes=len(text.encode()), analyses=tried, matched=matched, exercise_used=ex or '',
                   height_closed=bool(used), height_how=o['height_how'],
                   calibration_file=bool(cal), on_bar=o['on_bar'], reps=d['full'], partials=d['partials'],
                   labels={k: v for k, v in lab.items() if not k.startswith('_')})

    # source for the page and the row. Only when this reading counts the set as the row does (else the reps would not
    # be the row's reps): otherwise none, and the row's cells are left blank.
    summary['rep_cells'] = D.rep_cells(o) if matched else None

    # these summaries, never the pages): [rep number, mean speed up in m/s, partial]
    summary['rep_speeds'] = [[r['no'], r['mean'], bool(r['partial'])] for r in o['reps']]
    summary['runs'] = list(o.get('runs') or [])

    # (never from the exercise's name): 'down-first', 'up-first' or None (not known); the coach reads it with the tempo
    summary['order'] = o.get('order') if o.get('order') in ('down-first', 'up-first') else None

    summary['order_stated'] = bool(o.get('order_stated'))
    summary['order_found'] = o.get('order_found')
    _write(os.path.join(out_dir, rec + '.json'), json.dumps(summary, indent=1))

    S.refresh(out_dir, rec, old_key)

    from . import simple
    simple.write(path, out_dir)

    try:
        C.write(path, out_dir, n, c)
        _write(os.path.join(out_dir, rec + '.maths.json'), json.dumps(maths, separators=(',', ':')))
    except Exception:  # noqa: BLE001 (never in the way of the replay)
        pass
    try:
        summary['bytes'] = json.load(open(os.path.join(out_dir, rec + '.json')))['bytes']
    except (OSError, ValueError, KeyError):
        pass
    return dict(ok=True, html=hp, **summary)
