#!/usr/bin/env python3


import datetime
import fcntl
import hashlib
import json
import math
import mmap
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import liftfiles  # noqa: E402
import sheet  # noqa: E402
import today_page


def _dir():
    d = os.environ.get('TODAY_DIR')
    if d:
        return d
    if os.environ.get('SHEET_STATE'):
        return os.path.join(os.environ['SHEET_STATE'], 'today')
    return os.path.join(HERE, 'today')


TODAY_DIR = _dir()
REPLAYS = sheet.REPLAYS

# ------------------------------------------------------------------ the settings (one place for the unit)

# what the page shows; set only by that job, never by a request
SERVICE_WORDS = False


def _here(text):
    return text.replace('The service', 'The service').replace('the service', 'the service') if SERVICE_WORDS else text


UNIT = 'lb'
DEFAULT_BAR = 45.0
DEFAULT_PLATES = [45, 35, 25, 10, 5, 2.5]
KNOWN_PLATES = [55, 45, 35, 25, 15, 10, 5, 2.5, 1.25]       # what the page offers and the write accepts
BAR_MIN, BAR_MAX = 0.0, 100.0
# The bar as drawn: a standard 2.2 m bar; its collars' inner faces are 65.5 cm from the middle. "Just inside the
# collar" is 62 cm, the furthest the stick can be put.
BAR_CM = 220.0
COLLAR_CM = 65.5
EDGE_CM = 62.0
NAME_MAX = sheet.NAME_MAX
# the stick's size (M5Stack StickS3: 48 x 24 x 15 mm, buddy/docs/sticks3/)
STICK_MM = (48, 24, 15)


def _f(x):
    try:
        v = float(str(x).strip().rstrip('%'))
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _g(x):
    """A weight as people write it: 190, 2.5."""
    return '%g' % x


def key(name):
    return sheet.ex_key(name)


# ------------------------------------------------------------------ files (one writer at a time, atomic)
class _Lock:
    def __enter__(self):
        os.makedirs(TODAY_DIR, mode=0o700, exist_ok=True)
        self.f = open(os.path.join(TODAY_DIR, 'lock'), 'w')
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def _read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, obj):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            json.dump(obj, f, indent=1)
        os.replace(tmp, path)
    finally:
        os.umask(old)


def log(text):
    os.makedirs(TODAY_DIR, mode=0o700, exist_ok=True)
    old = os.umask(0o077)
    try:
        p = os.path.join(TODAY_DIR, 'writes.log')
        try:
            if os.path.getsize(p) > 256 * 1024:
                os.replace(p, p + '.1')
        except OSError:
            pass
        with open(p, 'a') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))
    finally:
        os.umask(old)


def settings():
    s = _read(os.path.join(TODAY_DIR, 'settings.json'), {})
    bar = _f(s.get('bar_lb'))
    plates = [p for p in (s.get('plates') or []) if p in KNOWN_PLATES]
    return {'unit': UNIT, 'bar_lb': DEFAULT_BAR if bar is None else bar,
            'plates': sorted(plates, reverse=True) if s.get('plates') is not None else list(DEFAULT_PLATES),
            'exercises': s.get('exercises') or {}, 'known_plates': KNOWN_PLATES, 'set': bool(s.get('bar_set_at')),
            'bar_set_at': s.get('bar_set_at')}


def _save_settings(fn):
    p = os.path.join(TODAY_DIR, 'settings.json')
    with _Lock():
        # A missing settings file is normal on first use. Never replace an unreadable history with defaults.
        try:
            with open(p) as f:
                s = json.load(f)
        except FileNotFoundError:
            s = {}
        if not isinstance(s, dict):
            raise ValueError('The saved settings could not be read.')
        result = fn(s)
        _write(p, s)
        return result


def set_bar(bar_lb, plates):
    """The bar's weight and the plates the gym has. Raises ValueError with a short reason."""
    b = _f(bar_lb)
    if b is None or not BAR_MIN <= b <= BAR_MAX or round(b * 4) != b * 4:
        raise ValueError('the bar must weigh 0 to %g %s' % (BAR_MAX, UNIT))
    if not isinstance(plates, list) or len(plates) > len(KNOWN_PLATES):
        raise ValueError('plates must be a list')
    ps = []
    for p in plates:
        v = _f(p)
        if v not in KNOWN_PLATES:
            raise ValueError('unknown plate size')
        if v not in ps:
            ps.append(v)
    ps = sorted((int(p) if float(p).is_integer() else p for p in ps), reverse=True)

    def fn(s):
        s['bar_lb'] = int(b) if b.is_integer() else b
        s['plates'] = ps
        s['bar_set_at'] = int(time.time())
    _save_settings(fn)
    return settings()


def clean_name(name):
    n = sheet._ascii(str(name or ''))
    if not n or len(n) > NAME_MAX:
        raise ValueError('an exercise name of 1 to %d letters' % NAME_MAX)
    return n


# out from its name; no default per name), kept here with the rest of the exercise's settings and read everywhere
# through one function each (stick_on, concentric_of, starts_of):
#   Handle includes machine grips and cable attachments. A loaded barbell alone has plates and a place along the bar.
#   A handle or another moving part can travel down during effort. Unstated direction defaults to up.
#   Starts with 'eccentric' or 'concentric'. An unstated order is found from each set's movement.
# Keep the existing day-level on_changes for the coach, separately from the private recording-time history.
DOWN_MOUNTS = ('handle', 'moving part')
MACHINE = ('weight stack',) + DOWN_MOUNTS
ON_VALUES = ('bar', 'body') + MACHINE
MACHINE_MAX = 48
CONCENTRIC = ('up', 'down')
STARTS = ('eccentric', 'concentric')
DOWN_ONLY = ('the stick can move down during effort on a machine handle or another moving part. '
             'A weight stack rises during effort.')


def is_bar(on):
    return on == 'bar'


def on_machine(on):
    return on in MACHINE


def _entry(name):
    return settings()['exercises'].get(key(name)) or {} if name else {}


def stick_on(name):
    """Where the stick is for the exercise, as a person or the coach stated it (ON_VALUES), or None (not stated)."""
    on = _entry(name).get('on')
    return on if on in ON_VALUES else None


def concentric_of(name):
    """'up' or 'down': which way the stick moves during the concentric ('up' unless stated)."""
    c = _entry(name).get('concentric')
    return c if c in CONCENTRIC else 'up'


def starts_of(name):
    """'eccentric' | 'concentric' as stated, or None (not stated: each set's order is read from its movement)."""
    v = _entry(name).get('starts')
    return v if v in STARTS else None


def _changes(entry):
    return [c for c in entry.get('on_changes') or [] if isinstance(c, dict) and c.get('day')]


def on_changes(name):
    """[{day, was, now}] each day "Stick on" changed for the exercise after it had sets, oldest first."""
    return _changes(_entry(name))


def on_change_words(name):
    """One sentence (guide.ON_CHANGED) about the latest day "Stick on" changed for the exercise after it had sets, or ''."""
    ch = on_changes(name)
    if not ch:
        return ''
    import guide
    c = ch[-1]
    return guide.ON_CHANGED % (c['day'], '"%s"' % c['was'] if c.get('was') else 'not stated', '"%s"' % c.get('now'))


def _facts(e):
    stated = e.get('concentric') in CONCENTRIC
    on = e.get('on') if e.get('on') in ON_VALUES else None
    out = dict(stick_on=on, concentric=e['concentric'] if stated else 'up', concentric_stated=stated,
               starts=e.get('starts') if e.get('starts') in STARTS else None, on_changes=_changes(e))
    if on_machine(on) and e.get('machine'):
        out['machine'] = e['machine']
    return out


def facts(name):
    """Read the whole setup from a single settings version."""
    return _facts(_entry(name))


def _has_sets(n):
    """True when a set of the exercise has arrived (the replay summaries kept here, or a day's snapshot)."""
    return key(n) in keys_with_sets()


def _empty(e):
    """An entry that states nothing any more (no place, no fact, never asked on the page): dropped."""
    return not (e.get('on') or e.get('sides') or e.get('concentric') or e.get('starts') or e.get('asked'))


# its card opens them under "New exercise: ...". "Asked" is kept here per exercise (the time), set by the page when the
# person taps Done or makes any choice on the card; from then on the card shows them folded under one line. Not a fact
# of the exercise: never in the sheet, never given to the coach.
def asked_of(name):
    """True when the page has asked the person about this exercise (Done tapped, or a choice made on its card)."""
    return bool(_entry(name).get('asked'))


def set_asked(name):
    """Remembers that the page asked about the exercise (its card opens by itself no more). Returns True."""
    n = clean_name(name)

    def fn(s):
        e = s.setdefault('exercises', {}).setdefault(key(n), {'name': n})
        if not e.get('asked'):
            e['asked'] = int(time.time())
    _save_settings(fn)
    return True


def keys_with_sets(summ=None):


    out = set()
    try:
        summ = summaries() if summ is None else summ
        out |= {key((s.get('labels') or {}).get('exercise')) for s in summ.values()}
    except Exception:  # noqa: BLE001
        pass
    for f in _days_files():
        for v in ((_read(os.path.join(TODAY_DIR, 'days', f), {}).get('sets') or {}).values()):
            out.add(key(((v or {}).get('row') or {}).get('Exercise')))
    out.discard(key(''))
    return out


def machine_text(value):
    """Optional machine identity. A blank clears it."""
    if not isinstance(value, str) or not value.isprintable() or len(value) > MACHINE_MAX:
        raise ValueError('machine must be plain text up to %d characters' % MACHINE_MAX)
    return value.strip()


def _setup_fields(entry):
    """Only the facts that can change a recording's setup. Bar details can be dormant on another mount."""
    fields = ['on', 'concentric', 'starts']
    if entry.get('on') == 'bar':
        fields += ['cm', 'usb']
    elif on_machine(entry.get('on')):
        fields.append('machine')
    return {k: entry[k] for k in fields if k in entry}


def _remember_setup(s, k, old, new, now):
    before, after = _setup_fields(old), _setup_fields(new)
    if before == after:
        return
    history = s.setdefault('setup_history', {}).setdefault(k, [])
    if not history and before:
        # The first edit after upgrade must retain the pre-upgrade default for offline recordings.
        effective = max(old.get(field) or 0 for field in ('at', 'concentric_at', 'starts_at'))
        history.append(dict(at=effective, facts=before))
    history.append(dict(at=now, facts=after))


def _change_setup(n, on, concentric, starts, machine, has_sets, position=None):
    """Both placement and coach writes validate and publish one complete version under the settings lock."""
    if on is not None and on not in ON_VALUES:
        raise ValueError('stick on must be one of %s' % ', '.join('"%s"' % x for x in ON_VALUES))
    if concentric is not None and concentric not in CONCENTRIC + ('',):
        raise ValueError('concentric must be "up" or "down"')
    if starts is not None and starts not in STARTS + ('',):
        raise ValueError('starts must be "eccentric" or "concentric", or blank (not stated: each set read from its '
                         'movement)')
    if machine is not None:
        machine = machine_text(machine)
    k = key(n)

    def fn(s):
        exercises = s.setdefault('exercises', {})
        prev = exercises.get(k) or {}
        e = dict(prev, name=n)
        now = int(time.time())
        was = prev.get('on')
        if on is not None and on != was:
            e.update(on=on, at=now)
            if was in ON_VALUES and (has_sets or _has_sets(n)):
                e['on_changes'] = list(prev.get('on_changes') or []) + [
                    dict(day=sheet.today_here().isoformat(), was=was, now=on)]
            # The first phase describes the exercise. Direction describes this particular mount.
            e.pop('concentric', None)
            e.pop('concentric_at', None)
            if not on_machine(on):
                e.pop('machine', None)
        if position is not None and position != (e.get('cm'), e.get('usb')):
            e.update(cm=position[0], usb=position[1], at=now)
        if concentric == 'down' and e.get('on') not in DOWN_MOUNTS:
            raise ValueError(DOWN_ONLY)
        if machine is not None:
            if machine:
                if not on_machine(e.get('on')):
                    raise ValueError('machine needs a handle, weight stack or other moving part')
                e['machine'] = machine
            else:
                e.pop('machine', None)
        for field, value in (('concentric', concentric), ('starts', starts)):
            if value is None:
                continue
            if not value:
                e.pop(field, None)
                e.pop(field + '_at', None)
            elif e.get(field) != value:
                e[field], e[field + '_at'] = value, now
        _remember_setup(s, k, prev, e, now)
        if _empty(e):
            exercises.pop(k, None)
        else:
            exercises[k] = e
        return e
    return _save_settings(fn)


def set_placement(name, on, cm=None, usb=None, has_sets=False):
    """Change the mount, optionally setting the bar position. Keep the last bar position for a return to the bar."""
    n = clean_name(name)
    if on is None:
        raise ValueError('on must be one of %s' % ', '.join('"%s"' % x for x in ON_VALUES))
    position = None
    if on == 'bar' and (cm is not None or usb is not None):
        c = _f(cm)
        if c is None or abs(c) > EDGE_CM:
            raise ValueError('the place must be within %g cm of the middle' % EDGE_CM)
        if usb not in ('left', 'right'):
            raise ValueError('usb must be "left" or "right"')
        position = (round(c), usb)
    return _change_setup(n, on, None, None, None, has_sets, position)


def set_facts(name, on=None, concentric=None, starts=None, has_sets=False, machine=None):
    """Change upcoming sets together. None leaves a field alone, blank clears a direction, order or machine."""
    n = clean_name(name)
    if on is None and concentric is None and starts is None and machine is None:
        return dict(facts(n), exercise=n)
    e = _change_setup(n, on, concentric, starts, machine, has_sets)
    return dict(_facts(e), exercise=n)


# a fact a person gives (the Today page's switch, the coach's set_exercise, `sheet.py sides`), never worked out from the
# movement or the name. Kept with the stick's place for the exercise and written to the Exercises tab the same way. For
# such an exercise a count is a count A SIDE: the plan's 7 means 7 a side (14 lifts in the recording).
def sides_of(name):
    """True when the exercise is marked as done one side at a time."""
    if not name:
        return False
    return bool((settings()['exercises'].get(key(name)) or {}).get('sides'))


def set_sides(name, on):
    """Marks an exercise as done one side at a time (on=True) or both sides together (False, as before). Returns the
    setting now. Raises ValueError with a short reason."""
    n = clean_name(name)
    if not isinstance(on, bool):
        raise ValueError('on must be true or false')

    def fn(s):
        ex = s.setdefault('exercises', {})
        e = ex.get(key(n))
        if on:
            e = ex.setdefault(key(n), {'name': n})
            e['sides'], e['sides_at'] = True, int(time.time())
        elif e:
            e.pop('sides', None)
            e.pop('sides_at', None)
            if _empty(e):
                ex.pop(key(n), None)         # nothing else was set for it
    _save_settings(fn)
    return dict(exercise=n, one_side_at_a_time=sides_of(n))


# the page's other settings. Sets before it keep their weights, reps and e1RM in the coach's history; only their SPEED
# figures (mean Slowed and any other speed-based number) are left out of history and trends. Blank: every set counts.
def speeds_from():
    """The date (YYYY-MM-DD) speeds count from, or None (every set's speeds count)."""
    v = str(_read(os.path.join(TODAY_DIR, 'settings.json'), {}).get('speeds_from') or '')
    return v if re.match(r'^\d{4}-\d{2}-\d{2}$', v) else None


def set_speeds_from(day):
    """Sets the date (a 'YYYY-MM-DD' text or a datetime.date), or clears it (None). Raises ValueError."""
    if day is not None:
        day = datetime.date.fromisoformat(str(day)).isoformat()      # ValueError for anything else

    def fn(s):
        if day is None:
            s.pop('speeds_from', None)
            s.pop('speeds_from_at', None)
        else:
            s['speeds_from'], s['speeds_from_at'] = day, int(time.time())
    _save_settings(fn)
    return speeds_from()


def forget_placement(name):
    k = key(name)
    gone = []

    def fn(s):
        old = (s.get('exercises') or {}).pop(k, None)
        if old is not None:
            _remember_setup(s, k, old, {}, int(time.time()))
            gone.append(k)
    _save_settings(fn)
    return bool(gone)


def placement(name):
    """Where the stick sits for the exercise as the person set it, or None (an entry that only says "one side at a time"
    or states another fact sets no place)."""
    e = settings()['exercises'].get(key(name))
    return e if e and e.get('on') in ON_VALUES else None


# ------------------------------------------------------------------ plates
_PLATE_CACHE = {}


def load_side(target, plates):
    """The plates for one side (largest first) that come nearest to `target` without passing it: the most weight, then
    the fewest plates, then the larger plates. Any number of each plate."""
    U = 4                                     # quarter pounds: 1.25 is the smallest plate
    T = int(math.floor(target * U + 1e-9))
    ps = tuple(sorted({int(round(p * U)) for p in plates if p > 0}, reverse=True))
    ck = (T, ps)
    if ck in _PLATE_CACHE:
        return list(_PLATE_CACHE[ck])
    if T <= 0 or not ps:
        return []
    best = [None] * (T + 1)
    best[0] = ()
    rank = lambda t: (len(t), [-x for x in t])  # noqa: E731
    for a in range(1, T + 1):
        cand = None
        for p in ps:
            if p <= a and best[a - p] is not None:
                t = tuple(sorted(best[a - p] + (p,), reverse=True))
                if cand is None or rank(t) < rank(cand):
                    cand = t
        best[a] = cand
    out = []
    for a in range(T, -1, -1):
        if best[a] is not None:
            out = [x / U for x in best[a]]
            break
    out = [int(x) if float(x).is_integer() else x for x in out]
    if len(_PLATE_CACHE) > 500:
        _PLATE_CACHE.clear()
    _PLATE_CACHE[ck] = out
    return list(out)


def loading(weight, on='bar', st=None):
    """How `weight` is put together with the settings: dict(on, weight, bar, side (plates a side, largest first, for the
    bar) or plates (for the body), made, short (what is left over), words, state)."""
    st = st or settings()
    w = _f(weight)
    bar = st['bar_lb']
    if w is None:
        return dict(on=on, weight=None, state='none', words='No weight given.', side=[], plates=[], made=None, short=0,
                    bar=bar)
    if on_machine(on):
        return dict(on=on, weight=w, state='machine', side=[], plates=[], made=w, short=0, bar=None,
                    words='%s %s on the machine (the setting you log; no plates).' % (_g(w), UNIT))
    if on == 'body':
        if w <= 0:
            return dict(on=on, weight=w, state='body0', words='Body weight only: nothing added.', plates=[], side=[],
                        made=0, short=0, bar=None)
        ps = load_side(w, st['plates'])
        made = sum(ps)
        short = round(w - made, 2)
        words = '%s %s added' % (_g(w), UNIT)
        if ps and short <= 0:
            words += ' (%s).' % ' + '.join(_g(p) for p in ps) if len(ps) > 1 else '.'
        elif ps:
            words = ('%s %s added: the nearest the plates set here make is %s = %s %s, %s %s short.'
                     % (_g(w), UNIT, ' + '.join(_g(p) for p in ps), _g(made), UNIT, _g(short), UNIT))
        else:
            words += ': no plate set here is that light.'
        return dict(on=on, weight=w, state='body', words=words, plates=ps, side=[], made=made, short=max(0, short),
                    bar=None)
    if w < bar:
        return dict(on=on, weight=w, state='below', side=[], plates=[], made=bar, short=0, bar=bar,
                    words='%s %s is less than the empty bar (%s %s).' % (_g(w), UNIT, _g(bar), UNIT))
    if w == bar:
        return dict(on=on, weight=w, state='bar', side=[], plates=[], made=bar, short=0, bar=bar,
                    words='Just the bar: %s %s.' % (_g(bar), UNIT))
    side = load_side((w - bar) / 2, st['plates'])
    made = bar + 2 * sum(side)
    short = round(w - made, 2)
    if not side:
        words = ('No plates set here make %s %s: the nearest is the empty bar, %s %s, %s %s short.'
                 % (_g(w), UNIT, _g(bar), UNIT, _g(short), UNIT))
    else:
        words = '%s a side on a %s %s bar = %s %s' % (' + '.join(_g(p) for p in side), _g(bar), UNIT, _g(made), UNIT)
        words += '.' if short <= 0 else (': %s %s short of %s (the plates set here cannot make it exactly).'
                                         % (_g(short), UNIT, _g(w)))
    return dict(on=on, weight=w, state='exact' if short <= 0 else 'short', side=side, plates=[], made=made,
                short=max(0, short), bar=bar, words=words)


# ------------------------------------------------------------------ the plan as the page shows it (with notes)
WARM = re.compile(r'^\s*warm', re.I)        # a note that starts "warm-up" (guide.py, the Plan's Note)


def plan_rows(view):
    """The rows that apply in a plan view (sheet._view / sort_tabs), as the stick gets them PLUS each row's note and
    whether it is a warm-up (its note says "warm-up"). The same rows, in the same order, as view['items']."""
    if not view or not view.get('ok') or view.get('source') in (None, 'nothing'):
        return []
    tabs = view.get('tabs') or {}
    label = view.get('label', '')
    if view['source'] != 'plan':
        return []
    hd = (tabs.get('Plan') or {}).get('headers') or []
    rows = view['plan_dated'].get(view['day'], []) if label.startswith('plan for') else view['plan_undated']
    ci = sheet._cols(hd)
    low = [str(h).strip().lower() for h in hd]
    ni = low.index('note') if 'note' in low else None
    out = []
    for rn, row in rows:
        if sheet._blank(row):
            continue
        item, name, why = sheet._check_row(row, ci)
        if why or len(out) >= sheet.MAX_PLAN:
            continue
        note = sheet._cell(row, ni)
        out.append(dict(item, note=note[:300], warm=bool(WARM.search(note))))
    return out


def program_rows(view):


    if not view or not view.get('ok'):
        return []
    hd = ((view.get('tabs') or {}).get('Program') or {}).get('headers') or []
    ci = sheet._cols(hd)
    out = []
    for rn, row in view.get('program_today') or []:
        if sheet._blank(row):
            continue
        item, name, why = sheet._check_row(row, ci)
        if why or len(out) >= sheet.MAX_PLAN:
            continue
        out.append(dict(item, progression=sheet._cell(row, ci.get('prog'))[:guide_max()]))
    return out


def guide_max():
    import guide
    return guide.PROGRESSION_MAX


def view_for(day):
    """sheet's plan cache as it applies on `day` (never a call to Google), or None."""
    raw = sheet._load('plan.json', None)
    if not raw or 'tabs' not in raw:
        return None
    try:
        return sheet._view(raw, day)
    except Exception:  # noqa: BLE001
        return None


def _version(view, via):
    return dict(id=view['id'], read=view.get('read'), label=view.get('label'), source=view.get('source'),
                given_at=int(time.time()), via=via, items=plan_rows(view))


# ------------------------------------------------------------------ the day snapshots
def day_path(day):
    return os.path.join(TODAY_DIR, 'days', '%s.json' % day)


def _day(day):
    return _read(day_path(day), None) or {'day': day, 'plans': [], 'sets': {}}


def record_plan(view, via='the stick'):


    try:
        if not view or not view.get('ok') or not view.get('day'):
            return
        day = view['day']
        with _Lock():
            d = _day(day)
            new = _version(view, via)
            if d['plans'] and d['plans'][-1]['id'] == new['id'] and d['plans'][-1].get('items') == new['items']:
                return
            d['plans'].append(new)
            d['plans'] = d['plans'][-20:]
            _write(day_path(day), d)
    except Exception:  # noqa: BLE001
        pass


def capture_setup(exercise, start_epoch=None):
    """Resolve the recording's clock against the setup changes, including the first answer."""
    s = _read(os.path.join(TODAY_DIR, 'settings.json'), {})
    k = key(exercise)
    current = (s.get('exercises') or {}).get(k) or {}
    history = (s.get('setup_history') or {}).get(k) or []
    e = _setup_fields(current)
    if start_epoch and start_epoch > 0 and history:
        e = next((v['facts'] for v in reversed(history) if v['at'] <= start_epoch), None)
    elif len(history) > 1 or current.get('on_changes'):
        # A missing clock, or a recording older than the known history, cannot select a version.
        e = None
        if start_epoch and start_epoch > 0 and current.get('at') and current['at'] <= start_epoch:
            e = _setup_fields(current)  # legacy day-only change log
    return _snapshot(exercise, e)


def _snapshot(exercise, e):
    setup = dict(exercise=exercise, concentric=None, starts=None)
    placement = None
    if e is None:
        setup['uncertain'] = True
    else:
        if e.get('on') in ON_VALUES:
            placement = dict(e, name=exercise)
        for field, allowed in (('concentric', CONCENTRIC), ('starts', STARTS)):
            if e.get(field) in allowed:
                setup[field] = e[field]
    return dict(placement=placement, setup=setup)


def _same_setup(kept, rec, exercise):
    """A corrected exercise name must not carry over another exercise's placement."""
    saved = kept.get('row') or {}
    setup = kept.get('setup') or {}
    place = kept.get('placement') or {}
    original = setup.get('exercise', kept.get('setup_exercise', saved.get('Exercise', exercise)))
    return (saved.get('Recording', rec) == rec and key(original) == key(exercise)
            and key(place.get('name', exercise)) == key(exercise))


def saved_setup(row):
    """The recording's day entry, None if absent, or {} if the exercise was corrected."""
    rec = str(row.get('Recording') or '')
    if not sheet.REC_RE.fullmatch(rec):
        return {}
    # A corrected sheet date need not be the day the stick put in the recording name.
    for day in dict.fromkeys((_rec_day(rec), str(row.get('Date') or ''))):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
            continue
        kept = _day(day)['sets'].get(rec)
        if kept is None:
            continue
        return kept if _same_setup(kept, rec, row.get('Exercise') or '') else {}
    if not _rec_day(rec):
        s = _read(os.path.join(TODAY_DIR, 'settings.json'), {})
        kept = (s.get('undated_setups') or {}).get(rec)
        if kept is not None:
            return kept if _same_setup(kept, rec, row.get('Exercise') or '') else {}
    return None


def recorded_setup(row, kept=None):
    """What this recording can establish. Never fill missing answers from the exercise's current defaults."""
    rec, ex = row.get('Recording') or '', row.get('Exercise') or ''
    if not sheet.REC_RE.fullmatch(rec) or not key(ex):
        return {}
    if kept is None:
        kept = saved_setup(row) or {}
    if not _same_setup(kept, rec, ex):
        return {}
    setup = kept.get('setup') or {}
    if setup.get('uncertain'):
        return {'uncertain': True}
    place = kept.get('placement') or {}
    lab = {}
    if 'setup' not in kept:
        lab = sheet.replay_for_row(sheet.saved_replay(rec), row).get('labels') or {}
        if not isinstance(lab, dict):
            lab = {}
        if lab.get('uncertain') and not place:
            return {'uncertain': True}
    on = place.get('on') or lab.get('stick_on')
    out = {}
    if on in ON_VALUES:
        out['stick_on'] = on
    machine = place.get('machine') or (lab.get('machine') if on == lab.get('stick_on') else None)
    if on in MACHINE and machine:
        out['machine'] = machine
    direction = setup.get('concentric', place.get('concentric'))
    if not direction and lab.get('stick_on') == on:
        direction = lab.get('concentric')
    if on in ('bar', 'body', 'weight stack'):
        direction = 'up'
    if direction in CONCENTRIC:
        out['concentric_is'] = direction
    starts = setup.get('starts', place.get('starts', lab.get('starts')))
    if starts in STARTS:
        out['starts_with'] = starts
    return out


def _direction_note(note, down):
    """The automatic warning belongs to the first part. Preserve the person's words verbatim."""
    base, said = sheet.split_note(note)
    parts = [part for part in base.split('; ') if part and part != sheet.DOWN_NOTE]
    if down:
        parts.append(sheet.DOWN_NOTE)
    return ' | '.join(s for s in ('; '.join(parts), sheet.SAID + said if said else '') if s)


def correct_setup(row, setup):
    """Correct one live set. Recheck the sheet under its write lock before touching the account's day file."""
    from history import set_day
    if not isinstance(setup, dict) or set(setup) - {'stick_on', 'machine', 'starts_with', 'concentric_is'}:
        raise ValueError('Give the placement and movement for this set.')
    rec, ex = row.get('Recording') or '', row.get('Exercise') or ''
    on = setup.get('stick_on')
    if not sheet.REC_RE.fullmatch(rec) or not key(ex) or on not in ON_VALUES:
        raise ValueError('Choose a recorded set with an exercise and a stick location.')
    if ('starts_with' in setup and setup['starts_with'] not in STARTS + ('',)) or (
            'concentric_is' in setup and setup['concentric_is'] not in CONCENTRIC + ('',)):
        raise ValueError('Check which half comes first and which way the stick moves.')
    if setup.get('concentric_is') == 'down' and on not in ('moving part', 'handle'):
        raise ValueError(DOWN_ONLY)
    if machine_text(setup.get('machine', '')) and on not in MACHINE:
        raise ValueError('Only name a machine when the stick is on a machine.')
    with sheet.Locked():
        hits = [r for r in sheet.read_sets() if r.get('Recording') == rec]
        if len(hits) != 1 or sheet.is_deleted(rec) or key(hits[0].get('Exercise')) != key(ex):
            raise ValueError('This set has changed or is no longer available. Refresh the page.')
        live = hits[0]
        day = set_day(live)
        if not day or (row.get('Date') and set_day(row) != day):
            raise ValueError('Check the recording date.')
        iso = day.isoformat()
        path = day_path(iso)
        with _Lock():
            try:
                with open(path) as f:
                    d = json.load(f)
            except FileNotFoundError:
                d = dict(day=iso, plans=[], sets={})
            except ValueError:
                raise ValueError('The saved day could not be read.') from None
            if not isinstance(d, dict) or d.get('day', iso) != iso or not isinstance(d.get('sets'), dict):
                raise ValueError('The saved day could not be read.')
            kept = d['sets'].setdefault(rec, {})
            if (kept.get('row') or {}).get('Recording', rec) != rec:
                raise ValueError('The saved recording does not match this set.')
            prev = recorded_setup(live, kept)
            place = dict(name=live['Exercise'], on=on)
            if on == 'bar' and prev.get('stick_on') == on:
                old = kept.get('placement') or {}
                place.update({k: old[k] for k in ('usb', 'cm') if k in old})
            if on in MACHINE:
                machine = setup.get('machine', prev.get('machine', '')).strip()
                if machine:
                    place['machine'] = machine
            same = on == prev.get('stick_on') and place.get('machine') == prev.get('machine')
            direction = setup.get('concentric_is', prev.get('concentric_is') if same else None)
            starts = setup.get('starts_with', prev.get('starts_with'))
            old_note = live.get('Note') or ''
            note = _direction_note(old_note, direction == 'down')
            saved = {h: live[h] for h in sheet.TABLES['Sets']['headers'] if h in live}
            kept.update(row=dict(saved, Date=iso, Note=note), placement=place, setup_corrected_at=int(time.time()),
                        setup=dict(exercise=live['Exercise'], concentric=direction or None, starts=starts or None))
            if note != old_note:
                if sheet._need().update('Sets', {'Recording': rec}, {'Note': sheet.safe_text(note)}) != 1:
                    raise ValueError('Could not update the direction warning for this recording.')
            try:
                _write(path, d)
            except OSError:
                if note != old_note:
                    sheet._need().update('Sets', {'Recording': rec}, {'Note': sheet.safe_text(old_note)})
                raise
    if not os.environ.get('SHEET_NO_REPLAY'):
        sheet.spawn('setup-replay', rec)
    return recorded_setup(live, kept)


def _exact_item(items, plan_id, lb, exercise):
    """Resolve the stick's 1-based row and set. Compare its original load, even after a sheet correction."""
    i, n = lb.get('item'), lb.get('set_no')
    if (not plan_id or lb.get('plan_id') != plan_id or type(i) is not int or not 1 <= i <= len(items)
            or type(n) is not int):
        return None
    it = items[i - 1]
    ex = key(it.get('exercise'))
    sets = it.get('sets') or 1
    if (not ex or key(exercise) != ex or key(lb.get('exercise')) != ex or not 1 <= n <= sets
            or ('sets' in lb and lb['sets'] != sets)
            or ('reps' in lb and (lb['reps'] or None) != (it.get('reps') or None))):
        return None
    weight = _f(it.get('weight'))
    if weight is not None:
        weight = int(weight * 10 + .5) / 10  # the label stores tenths of a pound
    if 'weight' in lb and lb['weight'] != weight:
        return None
    if 'limit_from_plan' in lb and (lb.get('limit') if lb['limit_from_plan'] else None) != it.get('limit'):
        return None
    return it


def _plan_variation(plans, lb, exercise):
    """A plan id can recur after a note edit. Conflicting versions give no prescription."""
    found = set()
    for p in plans:
        it = _exact_item(p.get('items') or [], p.get('id'), lb, exercise)
        if it:
            found.add(it.get('variation') or '')
    # An unnamed variation is a real scope. An ambiguous join has no scope.
    return found.pop() if len(found) == 1 else None


# Movement describes what the lifter intends. It never supplies phase times, counts or sensor axes.
_MOVEMENT = {
    'origin': {'floor': 'Start on the floor.', 'rack': 'Start on the rack.', 'in_position': 'Start in position.',
               'other': 'Start elsewhere.'},
    'before': {'none': 'No separate pickup.', 'once': 'Move into position once before rep one.',
               'each_rep': 'Repeat the setup for each rep.'},
    'first': {'raise': 'Raise the weight first on each rep.', 'lower': 'Lower the weight first on each rep.'},
    'after': {'put_away': 'Put it away after the last rep.', 'rerack': 'Return it to the rack after the last rep.',
              'none': 'No separate finishing move.'},
    'sides': {'together': 'Both sides together.', 'blocks': 'One side, then the other.',
              'alternating': 'Alternate sides each rep.', 'one_side': 'Record each side separately.'},
}


def validate_movement(movement):
    """Accept only complete confirmed objects. Explicit null clears, omitted fields never cause a write."""
    if movement is None:
        return None
    if (not isinstance(movement, dict) or movement.get('source') != 'confirmed'
            or set(movement) - _MOVEMENT.keys() - {'source', 'detail'}):
        raise ValueError('Save only a movement description confirmed by the lifter.')
    for field, options in _MOVEMENT.items():
        v = movement.get(field)
        if not isinstance(v, str) or (v != 'unknown' and v not in options):
            raise ValueError('Check the movement field ' + field + '. Use unknown for unstated details.')
    detail = movement.get('detail', '')
    if not isinstance(detail, str) or not detail.isprintable() or len(detail) > 160:
        raise ValueError('Movement detail must be one line of up to 160 characters.')
    result = dict(movement)
    if detail.strip():
        result['detail'] = detail.strip()
    else:
        result.pop('detail', None)
        if all(result[k] == 'unknown' for k in _MOVEMENT):
            raise ValueError('Give at least one movement detail or skip setup.')
    return result


def _movement_record(ex, variation, movement):
    words = [choices[movement[k]] for k, choices in _MOVEMENT.items() if movement[k] in choices]
    if movement.get('detail'):
        words.append(movement['detail'])
    return dict(exercise=ex, variation=variation, movement=movement, at=int(time.time()),
                description=' '.join(words), missing=[k for k in _MOVEMENT if movement[k] == 'unknown'])


def _movement_history():
    return _read(os.path.join(TODAY_DIR, 'settings.json'), {}).get('movement_history', {})


def movement_defaults():
    """Only active descriptions in this account. Do not send old versions to the page or coach."""
    return [versions[-1]['record'] for scopes in _movement_history().values()
            for versions in scopes.values() if versions and versions[-1]['record']]


def movement_for(exercise, variation=''):
    versions = _movement_history().get(key(exercise), {}).get(sheet.variation_text(variation))
    return versions[-1]['record'] if versions else None


def set_movement(exercise, variation, movement):
    ex = clean_name(exercise) if isinstance(exercise, str) else ''
    if not key(ex):
        raise ValueError('Choose an exercise.')
    variation = sheet.variation_text(variation)
    movement = validate_movement(movement)

    def save(settings):
        versions = settings.setdefault('movement_history', {}).setdefault(key(ex), {}).setdefault(variation, [])
        previous = versions[-1]['record'] if versions else None
        if (previous or {}).get('movement') == movement:
            return previous
        record = _movement_record(ex, variation, movement) if movement else None
        at = record['at'] if record else int(time.time())
        if versions and versions[-1]['at'] > at:
            raise ValueError('Check the server clock before changing the movement.')
        versions.append(dict(at=at, record=record))
        return record
    return _save_settings(save)


def _movement_at(ex, variation, start, plans, lb):
    # Device clocks have one-second resolution. A same-second edit cannot be ordered safely.
    if variation is None or type(start) is not int or not 0 < start <= time.time():
        return None
    if not any(type(p.get('given_at')) is int and 0 < p['given_at'] <= start
               and _exact_item(p.get('items') or [], p.get('id'), lb, ex) for p in plans):
        return None
    versions = _movement_history().get(key(ex), {}).get(variation, [])
    for version in reversed(versions):
        if version['at'] <= start:
            return version['record'] if version['at'] < start else None


def recorded_movement(row, kept=None):
    """Read only the original snapshot or a correction for this recording and variation."""
    rec, ex = row.get('Recording'), row.get('Exercise')
    if not rec or not sheet.REC_RE.fullmatch(rec) or not key(ex):
        return None
    if kept is None:
        day = _rec_day(rec) or row.get('Date') or ''
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(day)):
            return None
        kept = (_day(day).get('sets') or {}).get(rec) or {}
    if (kept.get('row') or {}).get('Recording') != rec:
        return None
    edits = kept.get('movement_edits') or []
    record = edits[-1]['record'] if edits else kept.get('movement')
    if not record or key(record['exercise']) != key(ex):
        return None
    facts = variations(rec, ex, kept)
    if record['variation'] != facts.get('actual_variation', facts.get('planned_variation', '')):
        return None
    return record


def correct_movement(row, movement):
    """Recheck identity under the same locks as a setup correction. Never remeasure a set here."""
    from history import set_day
    movement = validate_movement(movement)
    rec, ex = row.get('Recording') or '', row.get('Exercise') or ''
    if not sheet.REC_RE.fullmatch(rec) or not key(ex):
        raise ValueError('Choose a recorded exercise.')
    with sheet.Locked():
        hits = [v for v in sheet.read_sets() if v.get('Recording') == rec]
        if len(hits) != 1 or sheet.is_deleted(rec) or key(hits[0].get('Exercise')) != key(ex):
            raise ValueError('This set has changed or is no longer available. Refresh the page.')
        day = set_day(hits[0])
        if not day or (row.get('Date') and set_day(row) != day):
            raise ValueError('Check the recording date.')
        iso = day.isoformat()
        with _Lock():
            d = _day(iso)
            kept = d['sets'].get(rec)
            if (d.get('day') != iso or not kept or kept.get('row', {}).get('Recording') != rec
                    or key(kept['row'].get('Exercise')) != key(ex)):
                raise ValueError('No matching saved record for this set.')
            facts = variations(rec, ex, kept)
            variation = facts.get('actual_variation', facts.get('planned_variation', ''))
            previous = recorded_movement(row, kept)
            if (previous or {}).get('movement') == movement:
                return previous
            record = _movement_record(ex, variation, movement) if movement else None
            kept.setdefault('movement_edits', []).append(dict(at=int(time.time()), record=record))
            _write(day_path(iso), d)
            return record


def variations(rec, exercise, kept):
    """Only the two independent facts saved for this recording and exercise. No display fallback."""
    ex = key(exercise)
    if not ex or (kept.get('row') or {}).get('Recording', rec) != rec:
        return {}
    out = {}
    if kept.get('planned_variation') and key((kept.get('plan_label') or {}).get('exercise')) == ex:
        out['planned_variation'] = kept['planned_variation']
    if kept.get('actual_variation') and key(kept.get('actual_variation_exercise')) == ex:
        out['actual_variation'] = kept['actual_variation']
    return out


def set_variation(day, row, value):
    """Called under the sheet lock, in the same lock order as an upload. Never alter the arrival facts."""
    value = sheet.variation_text(value)
    rec, ex = row['Recording'], row.get('Exercise') or ''
    if not sheet.REC_RE.fullmatch(rec) or sheet.is_deleted(rec) or (value and not key(ex)):
        raise ValueError('A variation needs a recorded set and a known exercise.')
    iso = day.isoformat()
    path = day_path(iso)
    with _Lock():
        # Unlike a read-only view, a correction must not replace an unreadable day with an empty one.
        try:
            with open(path) as f:
                d = json.load(f)
        except FileNotFoundError:
            d = dict(day=iso, plans=[], sets={})
        if not isinstance(d, dict) or d.get('day', iso) != iso or not isinstance(d.get('sets'), dict):
            raise ValueError('The saved training day could not be read.')
        kept = d['sets'].get(rec)
        if kept is None:
            if not value:
                return
            saved = {h: row[h] for h in sheet.TABLES['Sets']['headers'] if h in row}
            kept = d['sets'][rec] = dict(row=dict(saved, Date=iso))
        if (kept.get('row') or {}).get('Recording', rec) != rec:
            raise ValueError('The saved recording does not match this set.')
        if value:
            kept.update(actual_variation=value, actual_variation_exercise=ex)
        else:
            kept.pop('actual_variation', None)
            kept.pop('actual_variation_exercise', None)
        _write(path, d)


def record_set(srow, rrows, arrival=None):


    try:
        day = str(srow.get('Date') or '')
        rec = str(srow.get('Recording') or '')
        if not sheet.REC_RE.fullmatch(rec):
            return
        if not day and not _rec_day(rec) and arrival and 'setup' in arrival:
            # A clockless recording has no day file. Keep only its frozen setup for retry and Replay.
            def remember(s):
                s.setdefault('undated_setups', {}).setdefault(rec, {k: arrival[k] for k in ('placement', 'setup')})
            _save_settings(remember)
            return
        day = day or _rec_day(rec)
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
            return
        means = [[x.get('Rep'), _f(x.get('Mean speed (m/s)')), 'partial' in str(x.get('Note') or '')] for x in rrows]
        ex = srow.get('Exercise') or ''
        with _Lock():
            d = _day(day)
            kept = d['sets'].get(rec)
            if kept is None:
                if arrival is None:
                    # Direct callers without a queue item record the current settings explicitly.
                    arrival = _snapshot(ex, _setup_fields(_entry(ex))) if sheet.saved_replay(rec) is None else {}
                kept = dict(arrival, at=int(time.time()))
                lb = kept.get('plan_label') or file_label(rec)
                if lb and lb.get('from_plan'):
                    kept['plan_label'] = lb
                    variation = _plan_variation(d['plans'], lb, ex)
                    movement = _movement_at(ex, variation, kept.pop('movement_start', None), d['plans'], lb)
                    if movement:
                        kept['movement'] = movement
                    if variation:
                        kept['planned_variation'] = variation
            elif 'setup' not in kept and (kept.get('row') or {}).get('Exercise', ex) != ex:
                # A legacy placement may have no name. Keep its identity if a retry corrects the row.
                kept.setdefault('setup_exercise', kept['row']['Exercise'])
            kept.update(row=dict(srow), means=means, updated=int(time.time()))
            d['sets'][rec] = kept
            if not d['plans']:
                v = view_for(datetime.date.fromisoformat(day))
                if v and v.get('ok') and not sheet.plan_issues(v):
                    d['plans'].append(_version(v, 'the plan copy when the first set arrived'))
            _write(day_path(day), d)
        keep_figures(day)
    except Exception:  # noqa: BLE001
        pass


def keep_figures(day):
    """The day's figures, as the page shows them, written into its snapshot with the settings they used (for a history
    later). Never raises."""
    try:
        m = day_model(day)
        with _Lock():
            d = _day(day)
            d['figures'] = dict(m['figures'], at=int(time.time()), settings={k: m['settings'][k] for k in
                                                                              ('bar_lb', 'plates', 'unit')})
            d['estimates'] = {x['name']: dict(epley=x.get('epley')) for x in m['exercises']}
            _write(day_path(day), d)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ the recorded sets of a day
_LB_CACHE = {}


def file_label(rec):
    """The stick's own label in a recording (the plan row it was done for), or None."""
    if not sheet.REC_RE.fullmatch(rec):
        return None
    p = sheet.recording_path(rec)
    if not p:
        return None
    try:
        mt = os.stat(p).st_mtime_ns
        if _LB_CACHE.get(p, (None,))[0] == mt:
            return _LB_CACHE[p][1]
        # Coach history can read a year of legacy labels. Skip the samples in between.
        with open(p, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            lb = liftfiles.label(data, liftfiles.header(data))
        _LB_CACHE[p] = (mt, lb)
        return lb
    except (OSError, ValueError):
        return None


def summaries(with_deleted=False):


    out = {}
    try:
        names = os.listdir(REPLAYS)
    except OSError:
        return out
    gone = {} if with_deleted else sheet.deleted_sets()
    for f in names:
        rec = f[:-5]
        if not f.endswith('.json') or not sheet.REC_RE.match(rec) or rec in gone:
            continue
        if not os.path.isfile(os.path.join(REPLAYS, rec + '.html')):
            continue
        s = _read(os.path.join(REPLAYS, f), None)
        if isinstance(s, dict):
            out[rec] = s
    return out


def _rec_day(rec):
    m = re.match(r'^\d+-(\d{4})(\d{2})(\d{2})-', rec)
    return '%s-%s-%s' % m.groups() if m else ''


ROW_OF_LAB = {'exercise': 'Exercise', 'weight': 'Weight (lb)', 'date': 'Date', 'time': 'Time', 'reps': 'Reps',
              'partials': 'Partial reps', 'best': 'Best speed (m/s)', 'last': 'Last speed (m/s)', 'slowed': 'Slowed (%)',
              'counted_by': 'Counted by', 'actual': 'Actual reps', 'note': 'Note', 'limit': 'Limit (%)',
              'past': 'Past limit at rep'}


def sets_of(day, summ=None, snap=None):


    summ = summaries() if summ is None else summ
    snap = _day(day) if snap is None else snap
    labels = sheet.load_labels()
    recs = set(r for r, s in summ.items() if str((s.get('labels') or {}).get('date') or _rec_day(r)) == day)
    recs |= set(snap.get('sets', {}))
    recs -= set(sheet.deleted_sets())
    out = []
    for rec in recs:
        s = summ.get(rec)
        kept = snap.get('sets', {}).get(rec) or {}
        row = dict(kept.get('row') or {})
        if s and s.get('labels'):
            for k, h in ROW_OF_LAB.items():
                if k in s['labels']:
                    row[h] = s['labels'][k]
        if str(row.get('Date') or day) != day:
            continue                                    # its date was corrected to another day
        out.append(row_set(rec, row, lb=kept.get('plan_label') or file_label(rec), lab=labels.get(rec), s=s, kept=kept))
    out.sort(key=lambda x: (x['time'], x['rec']))
    return out


def deleted_of(day, summ_all=None, snap=None):


    gone = sheet.deleted_sets()
    if not gone:
        return []
    summ_all = summaries(True) if summ_all is None else summ_all
    snap = _day(day) if snap is None else snap
    out = []
    for rec, v in gone.items():
        row = dict((snap.get('sets', {}).get(rec) or {}).get('row') or {})
        s = summ_all.get(rec)
        if s and s.get('labels'):
            for k, h in ROW_OF_LAB.items():
                if k in s['labels']:
                    row[h] = s['labels'][k]
        wh = v.get('what') or {}
        d = str(row.get('Date') or wh.get('date') or _rec_day(rec))
        if d != day:
            continue
        pick = lambda h, k: row.get(h) if str(row.get(h, '')).strip() != '' else wh.get(k, '')  # noqa: E731

        cnt = sheet.has_count(row) if row else True
        out.append(dict(rec=rec, time=str(pick('Time', 'time') or ''), exercise=str(pick('Exercise', 'exercise') or ''),
                        weight=_f(pick('Weight (lb)', 'weight')), reps=_f(pick('Reps', 'reps')) if cnt else None,
                        actual=str(row.get('Actual reps') or '').strip(), by=v.get('by', ''), at=v.get('at')))
    out.sort(key=lambda x: (x['time'], x['rec']))
    return out


def find_set(rec):

    s = summaries(True).get(rec)
    if s and s.get('labels'):
        return {h: s['labels'].get(k, '') for k, h in ROW_OF_LAB.items()}
    for f in _days_files():
        kept = (_read(os.path.join(TODAY_DIR, 'days', f), {}).get('sets') or {}).get(rec)
        if kept:
            return kept.get('row') or {}
    return None


def delete(rec):


    if not isinstance(rec, str) or not sheet.REC_RE.match(rec) or find_set(rec) is None:
        raise ValueError('no such set')
    try:
        r = sheet.delete_set(rec, sheet.BY_PAGE, now=False, wait=8)
    except sheet.SheetError:
        raise ValueError(_here('the service is busy writing a set; try again in a moment'))
    sheet.spawn('deleted-sync')
    return r


def restore(rec):
    """"Put back" on the page: the fact goes at once (the page shows the set again, from its own copies) and its rows
    are written to the sheet in the background. Raises ValueError with a short reason."""
    if not isinstance(rec, str) or not sheet.REC_RE.match(rec):
        raise ValueError('no such set')
    if not sheet.is_deleted(rec):
        raise ValueError('this set is not deleted')
    try:
        r = sheet.restore_set(rec, sheet.BY_PAGE, now=False, wait=8)
    except sheet.SheetError:
        raise ValueError(_here('the service is busy writing a set; try again in a moment'))
    sheet.spawn('deleted-sync', rec)
    return r


def row_set(rec, row, lb=None, lab=None, s=None, kept=None):


    kept = kept or {}
    actual = str(sheet.runs_text(lab)) if lab else str(row.get('Actual reps') or '').strip()
    n, runs = sheet.parse_reps(actual) if actual else (None, None)

    reps = _f(row.get('Reps')) if sheet.has_count(dict(row, **{'Actual reps': actual})) else None
    if s and s.get('rep_speeds') and s.get('matched'):
        means = [[x[0], x[1], x[2]] for x in s['rep_speeds']]
    else:
        means = kept.get('means') or []
    sides = sheet.row_sides(row)
    if sides and not (runs and len(runs) > 1):
        runs = sides
    if not runs and s and len(s.get('runs') or []) > 1:
        runs = s['runs']
    planned = _f(row.get('Planned reps'))
    if planned is None and lb and lb.get('reps'):
        planned = lb['reps']
    cb = str(row.get('Counted by') or '')


    src = 'said' if actual else sheet.count_source(cb)
    note = str(row.get('Note') or '')
    items = [x.strip() for x in sheet.split_note(note)[0].split(';')]

    # row's rep rows are the maths' own (they give "Partial reps" a number; the count's own rows leave it blank),
    # and the rows' own doubt about the best and last reps' speeds as before
    maths_rows = str(row.get('Partial reps', '')).strip() != ''

    doubtful = ('speeds doubtful' in items and maths_rows) or "reps' speeds doubtful" in note or \
        (src == 'none' and reps is None and str(row.get('Best speed (m/s)', '')).strip() != '')
    hard = sheet.unclear(dict(row, Note=note)) and reps is not None
    ask = (not actual) and sheet.worth_asking(dict(row, **{'Actual reps': actual}))
    why = []
    if hard:
        why.append('the movement does not show %s clearly' % _g(reps))
    elif ask:
        why.append('no count was given and the plan gave none')
    setup = recorded_setup(dict(row, Recording=rec), kept)
    movement = recorded_movement(dict(row, Recording=rec), kept)
    return dict(
        **({'setup': setup} if setup else {}),
        movement=movement,
        rec=rec, time=str(row.get('Time') or ''), exercise=str(row.get('Exercise') or ''),
        weight=_f(row.get('Weight (lb)')), reps=reps, partials=_f(row.get('Partial reps')) or 0,
        actual=actual, runs=runs if runs and len(runs) > 1 else None, done_reps=n if n is not None else reps,
        best=_f(row.get('Best speed (m/s)')), last=_f(row.get('Last speed (m/s)')),
        slowed=_f(row.get('Slowed (%)')), limit=_f(row.get('Limit (%)')), past=_f(row.get('Past limit at rep')),
        planned=planned, counted_by=cb if src != 'none' else sheet.NO_COUNT, ask=bool(ask), ask_why=why, source=src,
        hard=bool(ask and hard),
        doubtful=bool(doubtful), fell='moved or fell' in note, sides=sides,
        means=means, replay=('/replay/%s.html' % rec) if s else '',
        on_bar=(s or {}).get('on_bar'),
        placement=kept.get('placement', 'unknown') if _same_setup(kept, rec, row.get('Exercise') or '') else 'unknown',
        label=dict(set_no=lb.get('set_no'), sets=lb.get('sets'), weight=lb.get('weight'), reps=lb.get('reps'),
                   exercise=lb.get('exercise'), item=lb.get('item'), plan_id=lb.get('plan_id'))
        if lb and lb.get('from_plan') else None,
        answered=dict(source=lab.get('source'), at=lab.get('at'), replaced=lab.get('replaced'))
        if lab else None, **variations(rec, row.get('Exercise'), kept))


# ------------------------------------------------------------------ which plan a day shows
def _ago(t):
    if not t:
        return ''
    s = max(0, time.time() - t)
    if s < 90:
        return 'just now'
    if s < 3600:
        return '%d min ago' % round(s / 60)
    if s < 86400:
        return '%d h ago' % round(s / 3600)
    return '%d days ago' % round(s / 86400)


def plan_for_day(day, today, snap, sets):
    """(items, info) for the day: info = dict(source, words) saying where the plan comes from and how fresh it is."""
    d = datetime.date.fromisoformat(day)
    if day >= today.isoformat():
        v = view_for(d)
        if v and v.get('ok'):
            seen = sheet.stick_fetches().get('plan') or {}
            words = ('Plan as the sheet gave it %s (%s)%s. The service reads the sheet again whenever the stick asks for '
                     'its plan (when Lift is opened; every minute while Lift waits for a set, for 20 minutes after a '
                     'press or a set, then every 5; right after a set; and at once when asked on the stick), and when this page '
                     'is opened after 15 minutes without a read.' % (
                         _ago(v.get('read')), time.strftime('%H:%M', time.localtime(v.get('read') or 0)),
                         '; the stick last asked %s' % _ago(seen.get('at')) if seen.get('at') else ''))
            words = _here(words)
            if day > today.isoformat():
                words = 'The plan as the sheet has it now (read %s).' % _ago(v.get('read'))
            short = 'Plan read from the sheet %s (%s); how it is kept fresh: "About this page".' % (
                _ago(v.get('read')), time.strftime('%H:%M', time.localtime(v.get('read') or 0)))
            if day > today.isoformat():
                short = 'The plan as the sheet has it now (read %s).' % _ago(v.get('read'))
            items = plan_rows(v)
            issues = sheet.plan_issues(v)
            info = dict(id=v.get('id'), source='sheet', label=v.get('label'), words=words,
                        read=v.get('read'), short=short, row_count=len(items))
            if issues:
                # Show the same reasons as the coach, bounded even after a large paste.
                info.update(issue_count=len(issues), issues=[reason[:180] for reason in issues[:5]])
            return items, info
        if snap.get('plans'):
            p = snap['plans'][-1]
            return p['items'], dict(id=p.get('id'), source='kept', label=p.get('label'), read=p.get('read'),
                                    words=_here('Plan as the stick was last given it (the service has no newer copy).'))
        return [], dict(source='none', label='nothing', words=_here('The service has no copy of the plan yet.'))
    if snap.get('plans'):
        p = snap['plans'][-1]
        n = len(snap['plans'])
        return p['items'], dict(id=p.get('id'), source='kept', label=p.get('label'), read=p.get('read'),
                                words='The plan as the stick was given it that day%s.' % (
                                    ' (its last version of %d)' % n if n > 1 else ''))
    # no copy kept: what the recordings themselves say (the stick labels each set with the plan row it was done for)
    items, seen = [], {}
    for s in sets:
        lb = s.get('label')
        if not lb:
            continue
        k = (lb.get('plan_id'), lb.get('item'))
        if k in seen:
            continue
        seen[k] = True
        it = dict(exercise=lb['exercise'], weight=_f(lb.get('weight')), sets=lb.get('sets') or 1,
                  reps=lb.get('reps') or None, limit=None, note='', warm=False, _item=lb.get('item') or 0)
        if not any(x['exercise'] == it['exercise'] and x['weight'] == it['weight'] and x['sets'] == it['sets'] for x in
                   items):
            items.append(it)
    items.sort(key=lambda x: x['_item'])
    for x in items:
        x.pop('_item', None)
    if items:
        return items, dict(source='labels', label='from the recordings',
                           words=('No copy of this day\'s plan was kept (copies start on 2026-12-05). The planned sets '
                                  'shown are the plan rows the stick named on the recordings themselves; a row with no '
                                  'set recorded would not be known, and warm-ups are not marked.'))
    return [], dict(source='none', label='nothing', words='No plan is known for this day.')


# ------------------------------------------------------------------ matching sets to the plan
def match(items, sets, plan_id=None):
    """Reserve every exact slot before display fallback. A slot never supplies a recording's variation."""
    slots = []
    by_number = {}
    for i, it in enumerate(items):
        for k in range(1, int(it.get('sets') or 1) + 1):
            slots.append(dict(ex=it['exercise'], key=key(it['exercise']), item=i, set_no=k, sets=int(it.get('sets') or 1),
                              weight=_f(it.get('weight')), reps=it.get('reps'), limit=it.get('limit'),
                              warm=bool(it.get('warm')), note=it.get('note') or '', done=None))
            if it.get('variation'):
                slots[-1]['variation'] = it['variation']
            by_number[i + 1, k] = slots[-1]
    remaining = []
    for s in sets:
        lb = s.get('label') or {}
        if _exact_item(items, plan_id, lb, s['exercise']):
            slot = by_number[lb['item'], lb['set_no']]
            if slot['done'] is None:
                slot['done'] = s
                continue
        remaining.append(s)
    extras = []
    for s in remaining:
        kx = key(s['exercise'])
        lb = s.get('label') or {}
        # A repeated or incompatible label for this plan cannot claim a different row.
        # An extra set is labelled beyond the number of sets on its own row.
        if ((plan_id and lb.get('plan_id') == plan_id)
                or (lb.get('sets') and (lb.get('set_no') or 0) > lb['sets'])):
            extras.append(s)
            continue
        # A set from another version can still appear against a legacy plan, but must
        # never mark a different prescription complete.
        free = [x for x in slots if x['done'] is None and x['key'] == kx
                and not (lb.get('plan_id') and x.get('variation'))]
        same_w = [x for x in free if x['weight'] == s['weight']]
        pick = None
        if lb.get('set_no'):
            pick = next((x for x in same_w if x['set_no'] == lb['set_no']), None)
        pick = pick or (same_w[0] if same_w else None)
        if not pick:
            # Preserve the old exercise-only display fallback for rows without a prescription.
            pick = next((x for x in free if not x.get('variation')), None)
        if pick is None:
            extras.append(s)
        else:
            pick['done'] = s
    return slots, extras


def next_slot(slots, sets):
    """The set to do next: the first not-done plan set after the last one done (by the time it was done); else the first
    not-done set anywhere (one skipped); else None."""
    if not slots:
        return None
    done_at = [(x['done']['time'], x['done']['rec'], i) for i, x in enumerate(slots) if x['done']]
    start = (max(done_at)[2] + 1) if done_at else 0
    for x in slots[start:] + slots[:start]:
        if x['done'] is None:
            return x
    return None


def done_by_exercise(items, sets, plan_id=None):


    slots, extras = match(items, sets, plan_id)
    out = {}
    for x in slots:
        if x['done']:
            out.setdefault(x['key'], []).append((x['done'], bool(x['warm'])))
    for s in extras:
        out.setdefault(key(s['exercise']), []).append((s, False))
    return out


# ------------------------------------------------------------------ figures
def epley(weight, reps):
    return weight if reps == 1 else weight * (1 + reps / 30.0)


def one_run(s):
    """The reps of ONE run (7 a side is 7, not 14): the smaller run when the runs differ."""
    if s.get('runs'):
        return min(s['runs'])
    return s.get('done_reps')


MACHINE_EPLEY = ('Epley from the weight logged on this machine: for this machine only (another machine\'s settings, '
                 'or a barbell, do not compare).')


def epley_floor(done, on):
    """dict(value, weight, reps, rec) from the best working set, or dict(why) when there is none."""
    if on == 'body':
        return dict(why='Not for an exercise done on the body: only the added weight is known, not your body weight.')
    best, waiting = None, 0
    machine = on_machine(on)
    for s, warm in done:
        if warm or s['weight'] is None or s['weight'] <= 0:
            continue
        if s.get('ask'):
            waiting += 1
            continue
        r = one_run(s)
        if not r or r < 1:
            continue
        v = epley(s['weight'], r)
        if best is None or v > best['value']:
            best = dict(value=v, weight=s['weight'], reps=int(r), rec=s['rec'], runs=bool(s.get('runs')))
    if not best:
        return dict(why='No working set with a weight and a sure count yet%s.' % (
            ' (%d waiting for your count)' % waiting if waiting else ''))
    best['floor'] = int(math.floor(best['value']))
    best['waiting'] = waiting
    if machine:
        best['machine'] = True
        best['words'] = MACHINE_EPLEY
    return best


def exercise_on(name, summ, sets_of_ex, entry=None):
    """ON_VALUES' one and why: the person's own setting; else what the replays of its sets found ('bar' or 'body'); else
    a bar."""
    p = placement(name) if entry is None else entry
    if p and p.get('on') in ON_VALUES:
        return p['on'], 'your setting'
    k = key(name)
    seen = [s.get('on_bar') for s in summ.values()
            if key((s.get('labels') or {}).get('exercise')) == k and s.get('on_bar') in ('yes', 'no')]
    if seen:
        yes = seen.count('yes')
        return ('bar' if yes * 2 >= len(seen) else 'body'), 'what the replays of its sets found'
    return 'bar', 'assumed (no setting and no replay yet)'


def training_days(summ=None):
    summ = summaries() if summ is None else summ
    days = {str((s.get('labels') or {}).get('date') or _rec_day(r)) for r, s in summ.items()}
    try:
        for f in os.listdir(os.path.join(TODAY_DIR, 'days')):
            if f.endswith('.json'):
                d = _read(os.path.join(TODAY_DIR, 'days', f), {})
                if d.get('sets'):
                    days.add(f[:-5])
    except OSError:
        pass
    return sorted(x for x in days if re.match(r'^\d{4}-\d{2}-\d{2}$', x))


def planned_ahead(today, n=14):

    out = []
    for i in range(1, n + 1):
        d = today + datetime.timedelta(days=i)
        try:
            v = view_for(d)
            if v and v.get('ok') and plan_rows(v):
                out.append(d.isoformat())
        except Exception:
            pass
    return out


def day_model(day=None, today=None):
    """Everything the Today page shows for a day, as plain JSON."""
    today = today or sheet.today_here()
    day = day or today.isoformat()
    datetime.date.fromisoformat(day)               # raises ValueError for a bad day
    st = settings()
    summ_all = summaries(True)
    gone = sheet.deleted_sets()
    summ = {r: v for r, v in summ_all.items() if r not in gone}
    snap = _day(day)
    sets = sets_of(day, summ, snap)
    items, pinfo = plan_for_day(day, today, snap, sets)

    # shown folded and read-only on the page, never as the plan
    prog_day = []
    if not items and day >= today.isoformat():
        prog_day = program_rows(view_for(datetime.date.fromisoformat(day)))
    slots, extras = match(items, sets, pinfo.get('id'))
    nxt = next_slot(slots, sets) if day == today.isoformat() else None
    # the exercises, in plan order, then extras' exercises in the order they came
    order = []
    for x in slots:
        if x['key'] not in [o[0] for o in order]:
            order.append((x['key'], x['ex']))
    for s in extras:
        k = key(s['exercise'])
        if k not in [o[0] for o in order]:
            order.append((k, s['exercise'] or 'No exercise name'))
    exs = []
    loads = {}
    defaults = {(key(v['exercise']), v['variation']): v for v in movement_defaults()}
    with_sets = keys_with_sets(summ) if order else set()
    for k, name in order:
        mine = [x for x in slots if x['key'] == k]
        ext = [s for s in extras if key(s['exercise']) == k]
        alls = [x['done'] for x in mine if x['done']] + ext
        # A concurrent setup change must not put one mount and another mount's direction on a card.
        entry = st['exercises'].get(k) or {}
        fx = _facts(entry)
        on, on_why = exercise_on(name, summ, alls, entry)
        pl = entry if fx['stick_on'] else None
        rows = []
        for x in mine:
            rows.append(dict(kind='warm' if x['warm'] else 'work', set_no=x['set_no'], sets=x['sets'], item=x['item'],
                             weight=x['weight'], reps=x['reps'], limit=x['limit'], note=x['note'], done=x['done']))
            if x.get('variation'):
                rows[-1]['variation'] = x['variation']
        for s in ext:
            rows.append(dict(kind='extra', set_no=None, sets=None, item=None, weight=s['weight'], reps=None,
                             limit=None, note='', done=s))
        done = [(r['done'], r['kind'] == 'warm') for r in rows if r['done']]
        for r in rows:
            variation = r.get('variation') or ''
            if r['kind'] == 'extra' and r['done']:
                variation = r['done'].get('actual_variation') or r['done'].get('planned_variation') or ''
                if variation:
                    r['variation'] = variation
            r['movement'] = defaults.get((k, variation))
            w = r['done']['weight'] if r['done'] and r['done']['weight'] is not None else r['weight']
            lk = '%s|%s' % (on, '' if w is None else _g(w))
            if lk not in loads:
                loads[lk] = loading(w, on, st)
            r['load'] = lk
        n_work = sum(1 for r in rows if r['kind'] == 'work')
        n_warm = sum(1 for r in rows if r['kind'] == 'warm')

        has = bool(alls) or k in with_sets
        asked = bool(entry.get('asked'))
        # A coach can finish setup before the lifter first opens Today.
        ready = bool(pl and (on not in DOWN_MOUNTS or fx['concentric_stated'])
                     and all(r.get('movement') and r['movement']['movement']['first'] != 'unknown' for r in rows))
        ent = dict(name=name, key=k, on=on, on_why=on_why, placement=pl, rows=rows, sides=bool(entry.get('sides')),
                   concentric=fx['concentric'], concentric_stated=fx['concentric_stated'], starts=fx['starts'],
                   has_sets=has, asked=asked, ask_facts=not has and not asked and not ready,
                   planned_work=n_work, planned_warm=n_warm, done=len(done),
                   epley=epley_floor(done, on))
        ent['facts_line'] = today_page.facts_line(ent)
        exs.append(ent)
    figures = day_figures(slots, extras, sets, exs)
    # the days the arrows step through: every day with recorded sets, today, and the days ahead that have a plan

    nav = sorted(set(d for d in training_days(summ) if d <= today.isoformat()) | {today.isoformat()} |
                 set(planned_ahead(today)))
    prev = max((d for d in nav if d < day), default=None)
    nx = min((d for d in nav if d > day), default=None)
    nm = None
    if nxt:
        lk = '%s|%s' % (next(e['on'] for e in exs if e['key'] == nxt['key']), '' if nxt['weight'] is None else
                        _g(nxt['weight']))
        nm = dict(exercise=nxt['ex'], key=nxt['key'], weight=nxt['weight'], reps=nxt['reps'], set_no=nxt['set_no'],
                  sets=nxt['sets'], warm=nxt['warm'], limit=nxt['limit'], note=nxt['note'], load=lk, item=nxt['item'])
        if nxt.get('variation'):
            nm['variation'] = nxt['variation']
    out = dict(day=day, weekday=datetime.date.fromisoformat(day).strftime('%A'), today=today.isoformat(),
               is_today=day == today.isoformat(), future=day > today.isoformat(), prev=prev, next=nx, plan=pinfo,
               planned_any=bool(slots), program_day=prog_day, exercises=exs, next_set=nm, figures=figures, loads=loads,
               settings={k: st[k] for k in ('unit', 'bar_lb', 'plates', 'known_plates')},
               edge_cm=EDGE_CM, collar_cm=COLLAR_CM, bar_cm=BAR_CM, stick_mm=STICK_MM,
               deleted=deleted_of(day, summ_all, snap) if gone else [])

    # a note about an exercise of the day is also given with that exercise
    if out['is_today']:
        try:
            import notes
            nn = notes.page_notes(today)['notes']
        except Exception:  # noqa: BLE001 (never in the way of the page)
            nn = []
        out['notes'] = nn
        for e in exs:
            mine = [n for n in nn if n['key'] and n['key'] == e['key']]
            if mine:
                e['notes'] = mine
    pending = sheet.uploads.for_day(day, set(gone) | {s['rec'] for s in sets})
    if pending:
        out['pending'] = pending
    out['version'] = hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return out


def day_figures(slots, extras, sets, exs):
    on_of = {e['key']: e['on'] for e in exs}
    done = [s for s in sets]
    f = dict(sets=len(done), reps=0, first=None, last=None, past=0, with_mark=0, tonnage=0.0, per_ex=[], body=[],
             no_weight=0, partials=0)
    times = sorted(s['time'] for s in done if s['time'])
    if times:
        f['first'], f['last'] = times[0], times[-1]
    per = {}
    for s in done:
        r = s['done_reps'] or 0
        f['reps'] += int(r)
        f['partials'] += int(s['partials'] or 0)
        if s['limit'] and s['limit'] > 0:
            f['with_mark'] += 1
            if s['past']:
                f['past'] += 1
        k = key(s['exercise'])
        on = on_of.get(k, 'bar')
        if s['weight'] is None:
            f['no_weight'] += 1
            continue
        e = per.setdefault(k, dict(name=s['exercise'], on=on, lb=0.0, reps=0))
        e['lb'] += r * s['weight']
        e['reps'] += int(r)
    for k, e in per.items():
        e['lb'] = round(e['lb'], 1)
        (f['body'] if e['on'] == 'body' else f['per_ex']).append(e)
        if is_bar(e['on']):
            f['tonnage'] += e['lb']
    f['tonnage'] = round(f['tonnage'], 1)
    # what the plan adds up to (shown as "planned" before anything is done)
    p = dict(sets=len(slots), reps=0, tonnage=0.0, reps_unknown=0, body_added=0.0)
    for x in slots:
        if x['reps'] is None:
            p['reps_unknown'] += 1
            continue
        p['reps'] += int(x['reps'])
        if x['weight'] is not None:
            if on_of.get(x['key'], 'bar') == 'body':
                p['body_added'] += x['reps'] * x['weight']
            elif is_bar(on_of.get(x['key'], 'bar')):
                p['tonnage'] += x['reps'] * x['weight']
    p['tonnage'] = round(p['tonnage'], 1)
    f['planned'] = p
    f['plan_done'] = sum(1 for x in slots if x['done'])
    return f


# ------------------------------------------------------------------ an answer given on the page
def answer(rec, reps):
    """"How many reps did you do?" answered on the page: the same road as an answer on the stick or from the coach
    (sheet.page_answer: the label now, the sheet's "Actual reps" and the learning in the background). Raises ValueError
    with a short reason."""
    if not isinstance(rec, str) or not sheet.REC_RE.match(rec):
        raise ValueError('no such set')
    if isinstance(reps, bool):
        raise ValueError('reps must be a count')
    if isinstance(reps, (int, float)):
        reps = str(int(reps)) if float(reps).is_integer() else 'x'
    if not isinstance(reps, str) or not re.fullmatch(r'\d{1,2}(\+\d{1,2}){0,3}', reps.strip()):
        raise ValueError('reps must be a count 0 to 99, or runs such as 7+7')
    n, runs = sheet.parse_reps(reps.strip())
    if n is None or n > 99:
        raise ValueError('reps must be a count 0 to 99')
    if sheet.is_deleted(rec):
        raise ValueError('this set is deleted: put it back first')
    row = find_set(rec)
    if row is None or not sheet.recording_path(rec):
        raise ValueError('no such set')

    # recording in the state folder, never shown)
    counted = sheet.maths_count(dict(row, Recording=rec))
    return sheet.page_answer(rec, reps.strip(), str(row.get('Exercise') or ''), counted)


def _days_files():
    try:
        return [f for f in os.listdir(os.path.join(TODAY_DIR, 'days')) if f.endswith('.json')]
    except OSError:
        return []


def main(argv):
    if argv and argv[0] == 'day':
        print(json.dumps(day_model(argv[1] if len(argv) > 1 else None), indent=1))
    elif argv and argv[0] == 'plates' and len(argv) > 1:
        print(loading(argv[1], 'body' if '--body' in argv else 'bar')['words'])
    elif argv and argv[0] == 'forget-exercise' and len(argv) > 1:
        print('forgotten' if forget_placement(argv[1]) else 'no setting for it')
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
