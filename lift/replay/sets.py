import html
import json
import os
import re

START, END = '<!--sets-->', '<!--/sets-->'
BLOCK = re.compile(re.escape(START) + '.*?' + re.escape(END), re.S)
REC = re.compile(r'^[0-9]{1,5}(?:-[0-9]{8}-[0-9]{4})?(?:-[a-z0-9]{1,8})?$')


def esc(s):
    return html.escape(str(s), quote=True)


def group_key(lab):
    """(exercise, date) a set is grouped by, or None when either is blank (such a set shows no switcher)."""
    lab = lab or {}
    ex = ' '.join(str(lab.get('exercise') or '').split()).lower()
    d = str(lab.get('date') or '').strip()
    return (ex, d) if ex and d else None


def summaries(out_dir):
    out = []
    try:
        names = sorted(os.listdir(out_dir))
    except OSError:
        return out
    for f in names:
        rec = f[:-5]
        if not f.endswith('.json') or not REC.match(rec) or not os.path.isfile(os.path.join(out_dir, rec + '.html')):
            continue
        try:
            s = json.load(open(os.path.join(out_dir, f)))
        except (OSError, ValueError):
            continue
        s['recording'] = rec
        out.append(s)
    return out


def members(out_dir, key, all_=None):
    """The sets of one group, in the order they were done (the row's time, then the recording's number)."""
    if key is None:
        return []
    ss = [s for s in (all_ if all_ is not None else summaries(out_dir)) if group_key(s.get('labels')) == key]
    return sorted(ss, key=lambda s: (str((s.get('labels') or {}).get('time') or ''), s['recording']))


def chip_words(lab):
    lab = lab or {}
    reps = str(lab.get('reps') or '').strip()
    pr = str(lab.get('partials') or '').strip()
    if reps and pr not in ('', '0'):
        reps += '+%s' % pr
    try:
        w = '%g' % float(str(lab.get('weight') or '').strip())
    except ValueError:
        w = ''
    if w and reps:
        return '%s × %s' % (w, reps)
    if reps:
        return '%s rep%s' % (reps, '' if reps == '1' else 's')
    return w + ' lb' if w else 'set'


def block(group, rec):
    """The switcher's HTML for page `rec` (a bare marked block when the set has no siblings)."""
    if len(group) < 2:
        return START + END
    chips = []
    for n, s in enumerate(group, 1):
        lab = s.get('labels') or {}
        on = s['recording'] == rec
        chips.append('<a href="%s.html" class="chip%s"%s title="set %d of %d%s"><span>%s</span><small>set %d</small></a>'
                     % (esc(s['recording']), ' on' if on else '', ' aria-current="page"' if on else '', n, len(group),
                        (', ' + esc(lab['time'])) if lab.get('time') else '', esc(chip_words(lab)), n))
    return START + '<nav class="sets" aria-label="Sets of this exercise that day">%s</nav>' % ''.join(chips) + END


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


def refresh(out_dir, rec, old_key=None):
    """Writes the switcher again on every page of `rec`'s group (and of its old group, if it moved). Returns the
    recordings whose page changed."""
    all_ = summaries(out_dir)
    me = next((s for s in all_ if s['recording'] == rec), None)
    keys = {group_key(me.get('labels')) if me else None, old_key} - {None}
    todo = {rec: []}
    for k in keys:
        g = members(out_dir, k, all_)
        for s in g:
            todo[s['recording']] = g
    changed = []
    for r, g in todo.items():
        hp, jp = os.path.join(out_dir, r + '.html'), os.path.join(out_dir, r + '.json')
        try:
            text = open(hp, encoding='utf-8').read()
        except OSError:
            continue
        if not BLOCK.search(text):
            continue                      # a page made before the switcher: `replay all` makes it again
        new = BLOCK.sub(lambda _: block(g if any(s['recording'] == r for s in g) else [], r), text, count=1)
        if new == text:
            continue
        _write(hp, new)
        try:
            s = json.load(open(jp))
            s['bytes'] = len(new.encode())
            _write(jp, json.dumps(s, indent=1))
        except (OSError, ValueError):
            pass
        changed.append(r)
    return changed
