#!/usr/bin/env python3


import datetime
import json
import math
import os
import re
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import liftfiles  # noqa: E402
import sheet  # noqa: E402
import today as TD  # noqa: E402

TOKEN_CHARS = 3.0          # characters of compact JSON per token, a cautious estimate (no tokenizer on this machine)
NO_NAME = '(no exercise name)'


def tokens(obj):
    """About how many tokens a model reads for this answer (its JSON text / TOKEN_CHARS)."""
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    return int(math.ceil(len(text) / TOKEN_CHARS))


# ------------------------------------------------------------------ a set's day, its recording, its times
def set_day(row):
    """The day a set was done: from its recording's name (NNN-YYYYMMDD-HHMM), else the Date column as shown."""
    m = re.match(r'^\d{1,5}-(\d{4})(\d{2})(\d{2})-', str(row.get('Recording', '')))
    try:
        if m:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        pass
    d = str(row.get('Date', '')).strip()
    for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%Y/%m/%d', '%d %b %Y', '%b %d, %Y'):
        try:
            return datetime.datetime.strptime(d, fmt).date()
        except ValueError:
            pass
    return None


_HEAD = {}


def recording_times(rec):
    """(start epoch, length in s) from the recording's header on this machine, or (None, None): no file, or the stick's
    clock was not set when it was recorded."""
    p = sheet.recording_path(rec) if sheet.REC_RE.match(rec or '') else None
    if not p:
        return None, None
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return None, None
    if _HEAD.get(p, (None,))[0] != mt:
        h = liftfiles.head(p)
        _HEAD[p] = (mt, (h['start_epoch'] or None, float(h['seconds'])) if h else (None, None))
    return _HEAD[p][1]


def iso(t):

    return datetime.datetime.fromtimestamp(round(t)).astimezone().isoformat(timespec='seconds')


def utc_offset(t=None):
    """The zone's offset at time t (now by default) as "-08:00"."""
    z = datetime.datetime.fromtimestamp(t if t else datetime.datetime.now().timestamp()).astimezone().strftime('%z')
    return z[:3] + ':' + z[3:] if len(z) == 5 else z


def _rep_no(r):
    try:
        return int(float(str(r.get('Rep', '')).strip()))
    except (ValueError, OverflowError):
        return 0


def reps_by_recording(reps_rows):
    """{recording: its rep rows in rep order}, rows that are no longer reps ("not a rep (re-read)") left out (the same
    rows get_reps gives)."""
    out = {}
    for r in reps_rows or []:
        if str(r.get('Note') or '').startswith('not a rep'):
            continue
        out.setdefault(str(r.get('Recording', '')), []).append(r)
    for v in out.values():
        v.sort(key=_rep_no)
    return out


def _side(r):
    s = str(r.get('Side', '')).strip()
    return s if s in ('1', '2') else ''


def rep_speeds(rows):
    """"0.52, 0.50, 0.47?, 0.41" from a set's rep rows: the mean lifting speed of each FULL rep in order ("?" after a
    speed whose rep row says "speed doubtful"; "-" for a full rep whose speed is not known); a set done one side at a
    time gives side 1, then " | ", then side 2. '' when there are no rep rows."""
    def one(r):
        v = TD._f(r.get('Mean speed (m/s)'))
        txt = '-' if v is None else '%.2f' % v
        return txt + ('?' if v is not None and 'speed doubtful' in str(r.get('Note') or '') else '')
    full = [r for r in rows or [] if 'partial' not in str(r.get('Note') or '')]
    if not full:
        return ''
    if any(_side(r) for r in full):
        return ' | '.join(', '.join(one(r) for r in full if _side(r) == s) for s in ('1', '2')
                          if any(_side(r) == s for r in full))
    return ', '.join(one(r) for r in full)


def eccentric_times(rows):


    def one(r):
        v = TD._f(r.get('Eccentric (s)'))
        if v is None:
            return '-'
        unsure = 'Eccentric speed (m/s)' in r and TD._f(r.get('Eccentric speed (m/s)')) is None
        return '%.1f' % v + ('?' if unsure else '')
    full = [r for r in rows or [] if 'partial' not in str(r.get('Note') or '')]
    if not full:
        return ''
    if any(_side(r) for r in full):
        return ' | '.join(', '.join(one(r) for r in full if _side(r) == s) for s in ('1', '2')
                          if any(_side(r) == s for r in full))
    return ', '.join(one(r) for r in full)


def eccentric_timing(rows):
    """Spread of timed descents with usable speed, within each side of one set.

    The new start field is present only on verified, full descents with a known
    count and orientation. Avoid inferring reliability from older rows.
    """
    full = [r for r in rows if not any(s in str(r.get('Note') or '') for s in ('partial', 'not a rep'))]
    groups = {}
    for row in full:
        group = groups.setdefault(_side(row), [])
        start = TD._f(row.get('Eccentric starts at (s)'))
        duration = TD._f(row.get('Eccentric (s)'))
        speed = TD._f(row.get('Eccentric speed (m/s)'))
        if start is not None and start >= 0 and (duration or 0) > 0 and (speed or 0) > 0:
            group.append(duration)
    result = []
    for side, times in sorted(groups.items()):
        if len(times) < 3 or (not side and len(groups) > 1):
            continue
        mid = statistics.median(times)
        spread = statistics.median(abs(t - mid) for t in times)
        item = dict(used=len(times), full_reps=sum(_side(r) == side for r in full),
                    median_s=round(mid, 3), median_absolute_deviation_s=round(spread, 3))
        if side:
            item['side'] = int(side)
        result.append(item)
    return result


ORDER_WORDS = {'down-first': 'eccentric first', 'up-first': 'concentric first'}


def rep_order(info, concentric='up'):


    o = (info or {}).get('order')
    if concentric == 'down':
        o = {'down-first': 'up-first', 'up-first': 'down-first'}.get(o)
    return ORDER_WORDS.get(o, '')


def timing(sets_rows, reps_of):
    """{recording: dict(start, end, rest)} for every set: start and end as local times to the second (blank when the
    recording or its clock is not known); rest = seconds from the end of the recording before it ON THE SAME DAY to the
    start of this recording (so it includes the time the stick ran before the first lift and after the last); blank for
    the first set of a day, or when either recording's time is not known. reps_of is not used (kept for callers)."""
    items = []
    for row in sheet.live(sets_rows):
        rec = str(row.get('Recording', ''))
        if not rec:
            continue
        t0, secs = recording_times(rec)
        day = set_day(row)
        if t0:
            order = t0
            day = datetime.date.fromtimestamp(t0)
        else:
            try:
                hh, mm = str(row.get('Time', '')).split(':')[:2]
                order = datetime.datetime.combine(day, datetime.time(int(hh), int(mm))).timestamp() if day else 0
            except ValueError:
                order = 0
        items.append((day, order, rec, t0, secs))
    items.sort(key=lambda x: (x[0] or datetime.date.min, x[1], x[2]))
    out = {}
    prev = None
    for day, order, rec, t0, secs in items:
        o = dict(start=iso(t0) if t0 else '', end=iso(t0 + secs) if t0 and secs is not None else '', rest=None)
        if prev and prev[0] == day and day is not None and t0 and prev[3]:
            rest = t0 - (prev[3] + (prev[4] or 0))
            if rest >= 0:
                o['rest'] = int(round(rest))
        out[rec] = o
        prev = (day, order, rec, t0, secs)
    return out


# ------------------------------------------------------------------ the sets as the Today page reads them
def _label_of(row):
    """Last resort for display when the recording is gone. A note never identifies a plan or variation."""
    m = re.search(r'\bset (\d+) of (\d+)\b', sheet.split_note(str(row.get('Note') or ''))[0])
    if not m:
        return None
    return dict(from_plan=True, set_no=int(m.group(1)), sets=int(m.group(2)), exercise=str(row.get('Exercise') or ''),
                weight=TD._f(row.get('Weight (lb)')), reps=None, item=None, plan_id=None)


def recording_snapshot(row, cache):
    """Reuse one day file per request. None preserves legacy and corrected-date lookup paths."""
    rec = str(row.get('Recording') or '')
    d = set_day(row)
    if not d or not sheet.REC_RE.fullmatch(rec) or TD._rec_day(rec) != d.isoformat():
        return None
    if d not in cache:
        cache[d] = TD._day(d.isoformat()).get('sets') or {}
    if rec not in cache[d] and row.get('Date') != d.isoformat():
        return None
    return cache[d].get(rec) or {}


def variations(row, kept=None):
    """Set facts for an individual coach read, independent of the current plan."""
    rec = str(row.get('Recording') or '')
    d = set_day(row)
    if not d or not sheet.REC_RE.fullmatch(rec):
        return {}
    if kept is None:
        kept = (TD._day(d.isoformat()).get('sets') or {}).get(rec) or {}
    return TD.variations(rec, row.get('Exercise'), kept)


class Days:
    """Every set of the sheet as the Today page reads it, by day, with each day's matching to its plan: which sets were
    warm-ups and each exercise's Epley floor (today.py's, as on the page)."""

    def __init__(self, sets_rows, now=None):
        self.today = now or sheet.today_here()
        labels = sheet.load_labels()
        self.answers = {}
        self.rows = {}
        self.by_day = {}
        self._snapshots = {}
        self.no_date = 0
        for row in sheet.live(sets_rows):
            rec = str(row.get('Recording', ''))
            d = set_day(row)
            if not rec or d is None:
                self.no_date += 1
                continue
            if d not in self._snapshots:
                self._snapshots[d] = TD._day(d.isoformat())
            kept = (self._snapshots[d].get('sets') or {}).get(rec) or {}
            lb = kept.get('plan_label') or TD.file_label(rec) or _label_of(row)
            lab = labels.get(rec)
            if lab and lab.get('exercise') and sheet.ex_key(lab['exercise']) != sheet.ex_key(row.get('Exercise')):
                lab = None  # A renamed set must not inherit an answer for another exercise.
            if lab:
                self.answers[rec] = lab
            s = TD.row_set(rec, row, lb=lb, lab=lab, kept=kept)
            s['day'] = d
            s['key'] = sheet.ex_key(s['exercise']) or ''
            self.rows[rec] = row
            self.by_day.setdefault(d, []).append(s)
        for v in self.by_day.values():
            v.sort(key=lambda x: (x['time'], x['rec']))
        self.days = sorted(self.by_day)
        self._summ = None
        self._on = {}
        self._est = {}

    def on(self, k, name):
        """'bar' or 'body' for an exercise, as the Today page decides it (the person's setting, else the replays)."""
        if k not in self._on:
            if TD.placement(name) is None and self._summ is None:
                self._summ = TD.summaries()
            self._on[k] = TD.exercise_on(name, self._summ or {}, None)[0]
        return self._on[k]

    def day(self, d):
        """dict(warm: set of warm-up recordings, epley: {key: epley_floor's answer}) for one day."""
        if d not in self._est:
            sets = self.by_day.get(d, [])
            try:
                items, plan = TD.plan_for_day(d.isoformat(), self.today, self._snapshots[d], sets)
            except Exception:  # noqa: BLE001 (a day whose plan cannot be read: every set a working set, as extras)
                items, plan = [], {}
            done = TD.done_by_exercise(items, sets, plan.get('id'))
            warm = {s['rec'] for v in done.values() for s, w in v if w}
            ep = {}
            for k, v in done.items():
                name = v[0][0]['exercise']
                if k:
                    ep[k] = TD.epley_floor(v, self.on(k, name))
            self._est[d] = dict(warm=warm, epley=ep)
        return self._est[d]

    def names(self):
        """{key: the name as most recently written} for every exercise with a name."""
        out = {}
        for d in self.days:
            for s in self.by_day[d]:
                if s['key']:
                    out[s['key']] = s['exercise']
        return out

    def days_of(self, k):
        return [d for d in self.days if any(s['key'] == k for s in self.by_day[d])]


# ------------------------------------------------------------------ periods
def week_of(d):
    return d - datetime.timedelta(days=d.weekday())


def month_of(d):
    return datetime.date(d.year, d.month, 1)


def _months_between(a, b):
    return (b.year - a.year) * 12 + b.month - a.month + 1


def spacing(first, last):
    """(how, months per point) for at most 12 points over first..last: 'week' while that is 12 weeks or fewer, else
    'month', else N months a point."""
    weeks = (week_of(last) - week_of(first)).days // 7 + 1
    if weeks <= 12:
        return 'week', 0
    months = _months_between(first, last)
    if months <= 12:
        return 'month', 1
    return 'months', int(math.ceil(months / 12.0))


def period(d, how, k=1, origin=None):


    if how == 'session':
        return d.isoformat()
    if how == 'week':
        return week_of(d).isoformat()
    if how == 'month' or k <= 1:
        return d.strftime('%Y-%m')
    n = _months_between(origin, d) - 1
    a = n - n % k
    y0, m0 = origin.year, origin.month - 1
    start = datetime.date(y0 + (m0 + a) // 12, (m0 + a) % 12 + 1, 1)
    e = m0 + a + k - 1
    end = datetime.date(y0 + e // 12, e % 12 + 1, 1)
    return '%s..%s' % (start.strftime('%Y-%m'), end.strftime('%Y-%m'))


def _w(x):
    return int(x) if x is not None and float(x).is_integer() else x


def _speed_key(s, varied):
    """Only the recording can establish compatibility. An exercise default can change between sets."""
    setup = s.get('setup') or {}
    on = setup.get('stick_on')
    if setup.get('uncertain') or on not in TD.ON_VALUES or setup.get('concentric_is') != 'up':
        return None
    machine = setup.get('machine') or ''
    actual = s.get('actual_variation') or ''
    if not isinstance(machine, str) or not isinstance(actual, str):
        return None
    machine, actual = machine.strip(), actual.strip()
    if on in TD.MACHINE and not machine:
        return None
    if varied and not actual:
        return None
    return on, machine, actual


SLOWED_COUNT_ORDER = ('said', 'net', 'plan', 'unknown')


def _speed_summary(out, samples, varied):
    """Give the whole slowed column one meaning, even if the setup changed between periods."""
    groups = {}
    skipped = 0
    for period_label, s in samples:
        key = _speed_key(s, varied)
        if key is None:
            skipped += 1
            continue
        groups.setdefault(key, {}).setdefault(period_label, []).append(s)

    def describe(key):
        on, machine, actual = key
        setup = dict(stick_on=on, concentric_is='up')
        if machine:
            setup['machine'] = machine
        if actual:
            setup['actual_variation'] = actual
        return setup

    def mean(values):
        return round(sum(s['slowed'] for s in values) / len(values))

    def counts(values):
        # Keep the existing rows intact. Each vector counts only contributors to its own mean.
        tally = dict.fromkeys(SLOWED_COUNT_ORDER, 0)
        for s in values:
            source = s.get('speed_source', s.get('source'))
            tally[source if source in tally else 'unknown'] += 1
        return list(tally.values())

    details = {}
    notes = []
    if len(groups) == 1:
        key, values = next(iter(groups.items()))
        details['slowed_for'] = describe(key)
        details['slowed_counts'] = [counts(values.get(p, ())) for p in sorted(out)]
        for label, readings in values.items():
            out[label]['slowed'] = mean(readings)
    elif groups:
        # Bound the extra output even for a long history or a different machine name every day.
        if len(groups) <= 4 and sum(map(len, groups.values())) <= 48:
            details['slowed_groups'] = [
                dict(describe(key), rows=[[p, len(v), mean(v)] for p, v in sorted(values.items())],
                     slowed_counts=[counts(values[p]) for p in sorted(values)])
                for key, values in groups.items()]
            notes.append('Compare only within each slowed_groups entry [period, sets used, slowed].')
        else:
            notes.append('Too many different setups or variations to show together. See get_sets.')
    if skipped:
        notes.append('%d excluded from slowed for unknown setup or variation, or downward effort.' % skipped)
    if notes:
        details['slowed_note'] = ' '.join(notes)
    return details


def figures(days, k, periods, speeds_from=None, speed_details=None):
    """{period: dict(days, sets, top, top_rec, e1rm, estimate_rec, slowed)} for one exercise.
    Each period gives the days trained, sets recorded, the heaviest
    working weight with the most reps done at it ("205x5"; reps of ONE side for a set done one side at a time), the best
    Epley floor of a day in it (today.py's), and the mean "Slowed (%)" of its working sets (sets before speeds_from left
    out; None without a common setup and variation). periods: {day: label}. Pass an empty dict for
    speed_details to receive the comparison groups and any exclusions."""
    out = {}
    samples = []
    withheld = {}
    varied = False
    for d, lab in periods.items():
        est = days.day(d)
        mine = [s for s in days.by_day[d] if s['key'] == k]
        if not mine:
            continue
        f = out.setdefault(lab, dict(days=0, sets=0, top=None, top_rec=None, e1rm=None, estimate_rec=None, slowed=None))
        f['days'] += 1
        f['sets'] += len(mine)
        for s in mine:
            if s.get('planned_variation') or s.get('actual_variation'):
                varied = True
            if s['rec'] in est['warm']:
                continue
            r = TD.one_run(s)
            if s['weight'] is not None and s['weight'] > 0 and r:
                t = (s['weight'], int(r))
                if f['top'] is None or t > f['top']:
                    f['top'] = t
                    f['top_rec'] = s['rec']
            if not speeds_from or d.isoformat() >= speeds_from:
                if s.get('speed_withheld'):
                    reason = s['speed_withheld']
                    withheld[reason] = withheld.get(reason, 0) + 1
                elif s['slowed'] is not None:
                    samples.append((lab, s))
        ep = est['epley'].get(k) or {}
        if ep.get('floor') is not None and (f['e1rm'] is None or ep['floor'] > f['e1rm']):
            f['e1rm'] = ep['floor']
            f['estimate_rec'] = ep['rec']
    details = _speed_summary(out, samples, varied)
    if speed_details is not None:
        speed_details.update(details)
        if withheld:
            speed_details['slowed_withheld'] = withheld
    for f in out.values():
        f['top'] = '%sx%d' % (_w(f['top'][0]), f['top'][1]) if f['top'] else None
    return out


def small_history(days, k):
    """The start call's history of one exercise: first date, days trained, and at most 12 points over the whole time
    (by week while 12 weeks or fewer, else by month, else N months a point): period, best e1RM, top set, days."""
    ds = days.days_of(k)
    if not ds:
        return None
    how, n = spacing(ds[0], days.today)
    per = {d: period(d, how, n, ds[0]) for d in ds}
    fig = figures(days, k, per)
    rows = [[p, fig[p]['e1rm'], fig[p]['top'], fig[p]['days']] for p in sorted(fig)]
    by = {'week': 'week (from Monday)', 'month': 'month'}.get(how, '%d months' % n)
    return dict(first=ds[0].isoformat(), days=len(ds), by=by, cols=['period', 'e1rm', 'top', 'days'], rows=rows)


def consistency(days, first, last, how):
    """Days trained and sets recorded per week or month from first to last (every period, empty ones too), and the
    longest stretch of days with no set between two training days."""
    rows = {}
    d = first
    while d <= last:
        p = period(d, how)
        rows.setdefault(p, [p, 0, 0])
        d += datetime.timedelta(days=1)
    gap, at = 0, None
    prev = None
    for d in days.days:
        if not first <= d <= last:
            continue
        p = period(d, how)
        rows[p][1] += 1
        rows[p][2] += len(days.by_day[d])
        if prev and (d - prev).days - 1 > gap:
            gap, at = (d - prev).days - 1, (prev, d)
        prev = d
    out = dict(by='week (from Monday)' if how == 'week' else 'month', cols=['period', 'days', 'sets'],
               rows=[rows[p] for p in sorted(rows)])
    if at:
        out['longest_gap_days'] = gap
        out['longest_gap'] = '%s to %s' % (at[0].isoformat(), at[1].isoformat())
    return out


def last_weeks(days, n=8):
    """The start call's consistency: days trained and sets recorded in each of the last n weeks (from Monday, this week
    included)."""
    first = week_of(days.today) - datetime.timedelta(weeks=n - 1)
    c = consistency(days, first, days.today, 'week')
    c.pop('longest_gap_days', None)
    c.pop('longest_gap', None)
    return c
