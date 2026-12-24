import datetime
import html
import json
import os
import re

END_OFF_CM = 15.0      # an end this far from the start is said beside the graph (rests a few cm apart are ordinary drift)
STEP = 5               # every 5th reading of the page's 50 a second: 10 a second is plenty at this size
W, H = 360, 132        # the drawing's own units (it scales to the card's width)
L, R, T, B = 30, 6, 14, 16

_cache = {}


def esc(x):
    return html.escape(str(x if x is not None else ''), quote=True)


def page_data(path):
    """The data a replay page carries (its `const D=...;`), or None."""
    try:
        text = open(path, encoding='utf-8').read()
        i = text.index('const D=') + len('const D=')
        return json.JSONDecoder().raw_decode(text, i)[0]
    except (OSError, ValueError):
        return None


def series(replays, rec):
    """What the graph needs from one page: times (s), heights (cm), rep spans. Kept until the page's file changes."""
    p = os.path.join(replays, rec + '.html')
    try:
        m = os.stat(p).st_mtime_ns
    except OSError:
        return None
    hit = _cache.get(rec)
    if hit and hit[0] == m:
        return hit[1]
    d = page_data(p)
    out = None
    if d and d.get('t') and d.get('height') and len(d['t']) == len(d['height']):
        t, h = d['t'], d['height']
        ii = list(range(0, len(t), STEP))
        if ii[-1] != len(t) - 1:
            ii.append(len(t) - 1)
        out = dict(t=[t[i] for i in ii], h=[h[i] for i in ii], start=h[0], end=h[-1],
                   reps=[(r['start'], r['end'], r['no'], bool(r.get('partial'))) for r in d.get('reps') or []],
                   fell_at=d.get('fell_at'))
        out['simple'] = simple_line(replays, rec, t[-1])
        out['closed'] = closed_line(replays, rec, t[-1])
        out['maths'] = maths_line(replays, rec, t[-1])
    _cache[rec] = (m, out)
    return out


def simple_line(replays, rec, t_end):
    """The set's simple line (lift/replay/simple.py: no anchors, cannot drift, not true height), cut to the page's own
    length, or None when there is none."""
    try:
        o = json.load(open(os.path.join(replays, rec + '.simple.json')))
        fs, cm = float(o['fs']), [float(x) for x in o['cm']]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not fs > 0 or len(cm) < 2:
        return None
    pts = [(i / fs, v) for i, v in enumerate(cm) if i / fs <= t_end + 1e-6]
    return dict(t=[a for a, _ in pts], h=[b for _, b in pts]) if len(pts) >= 2 else None


def maths_line(replays, rec, t_end):
    """The general maths' own height line as the replay wrote it beside the page (<rec>.maths.json), or None."""
    try:
        o = json.load(open(os.path.join(replays, rec + '.maths.json')))
        fs, cm = float(o['fs']), [float(x) for x in o['cm']]
        reps, k = [], 0
        for a, b, part in o['reps']:
            k += 0 if part else 1
            reps.append((float(a), float(b), k, bool(part)))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not fs > 0 or len(cm) < 2:
        return None
    pts = [(i / fs, v) for i, v in enumerate(cm) if i / fs <= t_end + 1e-6]
    return dict(t=[a for a, _ in pts], h=[b for _, b in pts], reps=reps) if len(pts) >= 2 else None


def closed_line(replays, rec, t_end):
    """The line of lift/replay/closed.py (each rep measured by itself over the set's count), or a dict with only `why`,
    or None when there is no file."""
    try:
        o = json.load(open(os.path.join(replays, rec + '.closed.json')))
    except (OSError, ValueError):
        return None
    try:
        if o.get('why') or not o.get('cm'):
            return dict(why=str(o.get('why') or 'not made'))
        fs = float(o['fs'])
        pts = [(i / fs, float(v)) for i, v in enumerate(o['cm']) if i / fs <= t_end + 1e-6]
        reps = [(float(r['t0']), float(r['t1']), i + 1, r.get('travel_cm') is None) for i, r in enumerate(o['reps'])]
        tr = [float(r['travel_cm']) for r in o['reps'] if r.get('travel_cm') is not None]
        solid = [(float(a), float(b)) for a, b, w in o['parts'] if w == 'rep']
        return dict(t=[a for a, _ in pts], h=[b for _, b in pts], reps=reps, travel=tr, solid=solid, n=int(o['n']),
                    moved=float(o.get('misclosure_cm') or 0.0))
    except (KeyError, TypeError, ValueError):
        return dict(why='not readable')


def said_count(actual):
    """The count the person gave as one number ("7+7" is 14), or None when it is not plain numbers."""
    parts = [x.strip() for x in str(actual or '').split('+')]
    if not parts or not all(re.fullmatch(r'\d{1,3}', x) for x in parts):
        return None
    return sum(int(x) for x in parts)


def nice_step(span):
    for s in (10, 25, 50, 100):
        if span / s <= 5:
            return s
    return 200


def graph(s, kind=None):
    """kind None: the set's height as its replay draws it, its reps shaded. 'simple': the simple line on the same time
    axis, the same reps as outlines. 'closed': the trial line, its own reps shaded (unmeasured ones outlined), the
    set-up, pauses and put-down dashed (the least sure parts)."""
    src = s[kind] if kind else s
    t, h = src['t'], src['h']
    t1 = max(s['t'][-1], 1.0)
    lo, hi = min(h), max(h)
    step = nice_step(max(hi - lo, 20))
    lo = step * int((lo - 0.001) // step)
    hi = step * (int(hi // step) + 1)
    x = lambda v: L + (W - L - R) * v / t1                    # noqa: E731
    y = lambda v: T + (H - T - B) * (hi - v) / (hi - lo)      # noqa: E731
    o = ['<svg viewBox="0 0 %d %d" role="img" aria-label="%s">' % (W, H, {
        None: 'Bar height over the set, in centimetres',
        'simple': 'The simple line over the set: ups and downs, not true height',
        'maths': 'The general maths\' own height over the set, in centimetres',
        'closed': 'Height over the set worked out over its count, in centimetres'}[kind])]
    for a, b, no, part in (src['reps'] if kind in ('closed', 'maths') else s['reps']):
        o.append('<rect class="bd%s" x="%.1f" y="%d" width="%.1f" height="%d"/>' % (
            ' pt' if part or kind == 'simple' else '', x(a), T, max(1.5, x(b) - x(a)), H - T - B))
        o.append('<text class="rn" x="%.1f" y="%d" text-anchor="middle">%s</text>' % (
            (x(a) + x(b)) / 2, T - 4, ('(%d)' % no) if part else no))
    v = lo
    while v <= hi + 1e-6:
        o.append('<line class="%s" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>' % ('z' if v == 0 else 'g', L, W - R, y(v), y(v)))
        o.append('<text class="ax" x="%d" y="%.1f" text-anchor="end">%d</text>' % (L - 4, y(v) + 3.5, v))
        v += step
    sec = 5 if t1 <= 30 else 10 if t1 <= 90 else 30
    k = sec                      # (no label at 0: it would sit on the height axis's lowest number)
    while k <= t1:
        o.append('<text class="ax" x="%.1f" y="%d" text-anchor="middle">%d s</text>' % (x(k), H - 3, k))
        k += sec
    if s.get('fell_at') is not None:
        o.append('<line class="fall" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (x(s['fell_at']), x(s['fell_at']), T, H - B))
    pts = lambda a, b: ' '.join('%.1f,%.1f' % (x(p), y(q)) for p, q in zip(t, h) if a <= p <= b)   # noqa: E731
    if kind == 'closed':
        o.append('<polyline class="ln cl dz" points="%s"/>' % pts(0, t1 + 1))
        for a, b in src['solid']:
            o.append('<polyline class="ln cl" points="%s"/>' % pts(a - 0.05, b + 0.05))
    else:
        o.append('<polyline class="ln%s" points="%s"/>' % ({'simple': ' sm', 'maths': ' mt'}.get(kind, ''), pts(0, t1 + 1)))
    o.append('</svg>')
    return ''.join(o)


def count_from(lab):
    """Where the count the set is taken to have came from, in a few words (the row's "Counted by" and "Actual reps")."""
    cb = str(lab.get('counted_by') or '')
    if str(lab.get('actual') or '').strip() or 'you said' in cb:
        return 'what you said'
    if re.search(r'(^|: )the plan\b', cb):
        return 'the plan'
    return 'the stick\'s own count'


def card(s, summ):
    rec = summ['recording']
    lab = summ.get('labels') or {}
    c = s.get('closed')
    main = bool(c and not c.get('why'))
    reps = c['reps'] if main else s['reps']
    drawn = len([r for r in reps if not r[3]])
    said = said_count(lab.get('actual'))
    notes = []
    if said is not None and said != drawn:
        notes.append('You said %d; the graph shows %d' % (said, drawn))
    if main:
        if abs(c['moved']) >= END_OFF_CM:
            notes.append('Moved %d cm to end where it began' % round(abs(c['moved'])))
    else:
        off = s['end'] - s['start']
        if abs(off) >= END_OFF_CM:
            notes.append('Ends %d cm %s where it began' % (round(abs(off)), 'above' if off > 0 else 'below'))
    wt = str(lab.get('weight') or '').strip()
    head = '%s%s' % (esc(lab.get('exercise') or 'no name'), (' · %s lb' % esc(wt)) if wt else '')
    m = re.match(r'^(\d+)-\d{8}-(\d{2})(\d{2})', rec)
    sub = '%s%s · %d rep%s drawn' % (('Set %s · ' % m.group(1)) if m else '',
                                          ('%s:%s' % (m.group(2), m.group(3))) if m else esc(rec), drawn,
                                          '' if drawn == 1 else 's')
    if summ.get('on_bar') == 'no':
        sub += ' · not on a bar'
    if main:
        tr = c['travel']
        first = ('<span class="cp">Height (cm) worked out over the %d rep%s, from %s%s</span>' % (
            c['n'], '' if c['n'] == 1 else 's', esc(count_from(lab)),
            ('; travel %d to %d cm' % (round(min(tr)), round(max(tr)))) if tr else '') + graph(s, 'closed'))
        second = ('<span class="cp">The general maths\' own height (cm)</span>' + graph(s, 'maths')) if s.get('maths') else ''
    else:
        why = (c or {}).get('why')
        first = ('<span class="cp">Height (cm) from the general maths%s</span>' % (
            (': %s' % esc(why)) if why else '') + graph(s))
        second = ''
    return ('<a class="cd%s" href="/replay/%s.html"><span class="hd"><b>%s</b><span class="sb">%s</span></span>%s%s</a>' % (
        ' fl' if notes else '', esc(rec), head, sub,
        ''.join('<span class="nt">▲ %s</span>' % esc(n) for n in notes),
        first + second + (
            '<span class="cp">Simple line: cannot drift, not true height (cm)</span>' + graph(s, 'simple')
            if s.get('simple') else '')))


CSS = (':root{color-scheme:light dark;--page:#f3f3f1;--bg:#fff;--ink:#191919;--ink2:#5f5f5f;--grid:#e7e7e7;--axis:#bdbdbd;'
       '--c1:#257de0;--c2:#b4551c;--c3:#1f8a55;--band:rgba(37,125,224,.10);--warn:#8a4b00;--warnbg:#fdf0dc;--line:#e2e2df}'
       '@media (prefers-color-scheme:dark){:root{--page:#101010;--bg:#1b1b1b;--ink:#efefef;--ink2:#a3a3a3;--grid:#303030;'
       '--axis:#555;--c1:#338ced;--c2:#e9873f;--c3:#3fbf7f;--band:rgba(51,140,237,.16);--warn:#f3c27a;--warnbg:#3a2a10;--line:#2c2c2c}}'
       'body{margin:0;background:var(--page);color:var(--ink);font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}'
       'main{max-width:760px;margin:0 auto;padding:10px 12px 40px}h1{font-size:19px;margin:6px 0}'
       'h2{font-size:15px;margin:20px 0 6px}p.sub{color:var(--ink2);font-size:12.5px;margin:4px 0}'
       'a.bk{display:inline-flex;min-height:40px;align-items:center;font-size:14px;text-decoration:none;color:var(--c1)}'
       '.gr{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}'
       'a.cd{display:block;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:8px 8px 4px;'
       'text-decoration:none;color:inherit}a.cd.fl{border-color:var(--warn)}'
       '.hd{display:flex;flex-direction:column}.hd b{font-size:14px}.sb{color:var(--ink2);font-size:12px}'
       '.nt{display:inline-block;margin:4px 6px 0 0;padding:1px 7px;border-radius:9px;background:var(--warnbg);'
       'color:var(--warn);font-size:12px}svg{display:block;width:100%;height:auto;margin-top:4px}'
       '.g{stroke:var(--grid);stroke-width:1}.z{stroke:var(--axis);stroke-width:1}.ax{fill:var(--ink2);font-size:9.5px}'
       '.rn{fill:var(--ink2);font-size:9.5px}.bd{fill:var(--band)}.bd.pt{fill:none;stroke:var(--axis);stroke-dasharray:3 2}'
       '.ln{fill:none;stroke:var(--c1);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}'
       '.ln.sm{stroke:var(--c2)}.ln.mt{stroke:var(--c1);stroke-width:1.4}.ln.cl{stroke:var(--c3)}.ln.cl.dz{stroke-width:1.2;stroke-dasharray:3 3}.cp{display:block;margin-top:6px;color:var(--ink2);font-size:11.5px}'
       '.fall{stroke:var(--warn);stroke-width:1;stroke-dasharray:3 2}'
       '.jp{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}.jp a{padding:5px 10px;border:1px solid var(--line);'
       'border-radius:14px;background:var(--bg);text-decoration:none;color:var(--ink);font-size:13px}')


def page(replays, summaries, day_of, stamp):
    """summaries: the replay index's own list; day_of, stamp: its two helpers (the day a set belongs to, its order)."""
    sets = sorted(summaries, key=lambda s: (stamp(s), s['recording']), reverse=True)
    days = []
    flagged = 0
    for summ in sets:
        s = series(replays, summ['recording'])
        if not s:
            continue
        c = card(s, summ)
        flagged += ' fl"' in c[:20]
        d = day_of(summ)
        if not days or days[-1][0] != d:
            days.append((d, []))
        days[-1][1].append(c)
    body, jump = [], []
    for d, cards in days:
        try:
            title = datetime.date.fromisoformat(d).strftime('%A %Y-%m-%d')
        except ValueError:
            title = d or 'No date'
        jump.append('<a href="#d%s">%s (%d)</a>' % (esc(d), esc(title), len(cards)))
        # the day's sets in the order they were done
        body.append('<h2 id="d%s">%s</h2><div class="gr">%s</div>' % (esc(d), esc(title), ''.join(reversed(cards))))
    n = sum(len(c) for _, c in days)
    intro = ('<p class="sub">The height of every recorded set, in centimetres above where the set began. Days newest '
             'first, each day in the order it was done. Tap a graph for its replay.</p>'
             '<p class="sub">The first graph of a set is its height <b>worked out over its count</b>: the count you gave, '
             'else the plan\'s, else the stick\'s own. The reps are found from that count and each is measured by '
             'itself: it ends at the height it started, and the bar is still wherever it rested. The solid parts are '
             'the reps; the dashed parts (set-up, pauses, put-down) are the least sure. It cannot show depth changing '
             'from rep to rep. When the movement does not show the count clearly, the first graph is the general '
             'maths\' line instead, and the card says why.</p>'
             '<p class="sub">Under it, labelled, <b>the general maths\' own height</b> (the line used before) and the '
             '<b>simple line</b>: the up speed summed with a leak that forgets after a few seconds. The simple line '
             'cannot drift or drop a rep, but it is not true height: it sinks back to zero while the bar is held still '
             'and understates slow or long moves.</p>'
             '<p class="sub">%s</p>' % (
                 ('%d of %d sets carry a note (▲): the count you gave differs from the reps drawn, or the line ends, or '
                  'had to be moved, 15 cm or more from where it began.' % (flagged, n))
                 if flagged else 'No set carries a note.'))
    if not n:
        intro = '<p>No replays yet.</p>'
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
            'initial-scale=1"><meta name="robots" content="noindex"><title>Bar height, every set</title><style>%s</style>'
            '</head><body><main><a class="bk" href="/replay/">‹ All sets</a><h1>Bar height, every set</h1>%s'
            '<div class="jp">%s</div>%s</main></body></html>' % (CSS, intro, ''.join(jump) if len(jump) > 1 else '',
                                                                 ''.join(body)))
