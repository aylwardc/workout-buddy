#!/usr/bin/env python3


import datetime
import fcntl
import json
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sheet  # noqa: E402

TAB = 'Notes'
HEADERS = sheet.TABLES[TAB]['headers']
TEXT_MAX = 300
LIVE_MAX = 20
DATE_MAX_DAYS = 84            # 12 weeks
ENDED_DAYS = 7                # ended notes given with the live ones, by default
ENDED_DAYS_MAX = 365
REASON_MAX = 120
BY_MAX = 40
NEXT_WORKOUT = 'next workout'
NEXT_TIME = 'next time'
A_COACH = 'a coach'
BY_TAB = 'a person, in the tab'
BY_PAGE = 'ended on the Today page'
WHY = {'workout': 'next workout came', 'time': 'exercise was done', 'date': 'date passed'}
CACHE = 'notes.json'
ENDS_WORDS = ('Give until as one of: "next workout" (the note ends after the next day on which a set is recorded: today '
              'if no set has been recorded yet today, else the next day the user trains), a date YYYY-MM-DD (the note '
              'ends after that day; at most 12 weeks ahead), or "next time" with an exercise (the note ends after the '
              'next day that exercise is recorded).')


class NoteError(ValueError):
    """Refused, in plain words for whoever asked (the coach, the Today page). Nothing was written."""


# ------------------------------------------------------------------ time
def now_here():


    t = datetime.datetime.now().replace(second=0, microsecond=0)
    d = sheet.today_here()
    nn = os.environ.get('NOTES_NOW', '').strip()
    if nn:
        h, m = nn.split(':')
        t = t.replace(hour=int(h), minute=int(m))
    return datetime.datetime.combine(d, t.time())


def stamp(dt):
    return dt.strftime('%Y-%m-%d %H:%M')


_WRITTEN = ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%m/%d/%Y %H:%M:%S', '%m/%d/%Y %H:%M', '%m/%d/%Y %I:%M:%S %p',
            '%m/%d/%Y %I:%M %p', '%Y/%m/%d %H:%M', '%Y/%m/%d %H:%M:%S')


def parse_written(text):
    """A Written cell as shown -> a datetime, or None. A date alone is taken as the start of that day."""
    s = re.sub(r'\s+', ' ', str(text or '')).strip()
    if not s:
        return None
    for f in _WRITTEN:
        try:
            return datetime.datetime.strptime(s, f)
        except ValueError:
            pass
    try:
        d = sheet.parse_date(s)
        return datetime.datetime.combine(d, datetime.time(0, 0)) if d else None
    except ValueError:
        return None


def parse_until(text, strict=False):
    """('workout', None) | ('time', None) | ('date', date) | None (cannot be read). strict (what a coach gives): the
    two phrases or YYYY-MM-DD only; else (what a person typed) any date the sheet shows and a few spellings."""
    s = re.sub(r'\s+', ' ', str(text or '')).strip().lower().rstrip('.')
    if strict:
        if s == NEXT_WORKOUT:
            return ('workout', None)
        if s == NEXT_TIME:
            return ('time', None)
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
            try:
                return ('date', datetime.date.fromisoformat(s))
            except ValueError:
                return None
        return None
    s = re.sub(r'^(until|till|til) ', '', s)
    s = re.sub(r'^the ', '', s)
    if s in (NEXT_WORKOUT, 'next session', 'next training day', 'next day trained'):
        return ('workout', None)
    if s in (NEXT_TIME, 'next time it is done'):
        return ('time', None)
    try:
        d = sheet.parse_date(str(text or '').strip())
        return ('date', d) if d else None
    except ValueError:
        return None


# ------------------------------------------------------------------ the sets: which days have sets, at what time
def set_marks(sets_rows):
    """[(date, minute of the day or None, exercise key)] of every recorded set."""
    import history
    out = []
    for r in sets_rows or []:
        d = history.set_day(r)
        if not d:
            continue
        m = re.match(r'^\d{1,5}-\d{8}-(\d{2})(\d{2})', str(r.get('Recording', '')))
        mins = None
        if m:
            mins = int(m.group(1)) * 60 + int(m.group(2))
        else:
            t = re.match(r'^\s*(\d{1,2}):(\d{2})', str(r.get('Time', '')))
            if t:
                mins = int(t.group(1)) * 60 + int(t.group(2))
                if re.search(r'pm\s*$', str(r.get('Time', '')).lower()) and int(t.group(1)) < 12:
                    mins += 720
        out.append((d, mins, sheet.ex_key(r.get('Exercise', ''))))
    return out


def target_day(written, marks, key=None):
    """The day the note is for ("next workout", or "next time" of the exercise `key`), or None while no such day has
    come yet. A set recorded on the day the note was written, before it was written (same minute included), makes the
    first LATER day with sets the one; a set of unknown time that day counts as before."""
    wd, wm = written.date(), written.hour * 60 + written.minute
    c = [(d, m) for d, m, k in marks if key is None or k == key]
    before = any(d == wd and (m is None or m <= wm) for d, m in c)
    days = sorted({d for d, m in c if (d > wd if before else d >= wd)})
    return days[0] if days else None


# ------------------------------------------------------------------ one note, judged
def judge(row, marks, today, now=None, n=None):
    """What a Notes row says today: a dict with id, text, exercise, key, kind ('workout' | 'time' | 'date' | None when
    the end cannot be read), date, until (as typed), written (datetime), by, live, live_through (the last day it is
    live, None while not known yet), ended_on, ended (the Ended text, as written or as it would be written), noticed
    (True when the server would write Ended now), row (its row number in the tab)."""
    ex = str(row.get('Exercise', '') or '').strip()
    raw = str(row.get('Until', '') or '').strip()
    u = parse_until(raw)
    j = dict(id=str(row.get('Id', '') or '').strip(), text=str(row.get('Note', '') or '').strip(), exercise=ex,
             key=sheet.ex_key(ex), until=raw, kind=u[0] if u else None, date=u[1] if u else None,
             written=parse_written(row.get('Written')) or now or datetime.datetime.combine(today, datetime.time(0)),
             written_text=str(row.get('Written', '') or '').strip(), by=str(row.get('Written by', '') or '').strip(),
             live_through=None, ended_on=None, ended='', noticed=False, row=n, why_unreadable='')
    if j['kind'] == 'time' and not j['key']:
        j['kind'] = None
        j['why_unreadable'] = '"next time" needs an Exercise'
    elif j['kind'] is None:
        j['why_unreadable'] = ('Until is blank' if not raw else 'Until "%s" is not "next workout", "next time" or a date'
                               % raw[:40])
    if j['kind'] == 'date':
        j['live_through'] = j['date']
    elif j['kind'] in ('workout', 'time'):
        j['live_through'] = target_day(j['written'], marks, j['key'] if j['kind'] == 'time' else None)
    cell = str(row.get('Ended', '') or '').strip()
    if cell:
        j['ended'] = cell
        m = re.match(r'^(\d{4}-\d{2}-\d{2})', cell)
        try:
            j['ended_on'] = datetime.date.fromisoformat(m.group(1)) if m else None
        except ValueError:
            j['ended_on'] = None
    elif j['kind'] and j['live_through'] is not None and today > j['live_through']:
        j['ended_on'] = j['live_through'] + datetime.timedelta(days=1)
        why = WHY[j['kind']]
        if j['kind'] != 'date':
            why += ' (%s)' % j['live_through'].isoformat()
        j['ended'] = '%s: %s' % (j['ended_on'].isoformat(), why)
        j['noticed'] = True
    j['live'] = not j['ended']
    return j


def until_words(j, today):
    """When a live note ends, in plain words."""
    if not j.get('kind'):
        return 'end not readable (%s): treat it as live until the user says it no longer holds' % j['why_unreadable']
    if j['kind'] == 'date':
        d = j['date'] if isinstance(j['date'], datetime.date) else datetime.date.fromisoformat(j['date'])
        return 'until %s (through that day)' % d.isoformat()
    lt = j.get('live_through')
    lt = datetime.date.fromisoformat(lt) if isinstance(lt, str) else lt
    what = 'the next workout' if j['kind'] == 'workout' else 'the next time %s is recorded' % j['exercise']
    if lt is not None and lt == today:
        return 'until the end of today (today is %s)' % ('the next workout' if j['kind'] == 'workout' else
                                                         'the day %s was done' % j['exercise'])
    wr = j['written'] if isinstance(j['written'], datetime.datetime) else parse_written(j['written'])
    if wr and wr.date() == today:
        marks_before = j.get('before_today_set')
        if marks_before:
            return 'until %s (not today: sets were already recorded today when it was written)' % what
        return 'until %s (today, if %s today)' % (what, 'a set is recorded' if j['kind'] == 'workout' else 'it is done')
    return 'until %s' % what


def item(j, today, by=False, ended=False):
    """One note as the coach is given it."""
    o = {'id': j['id'] or None, 'text': j['text']}
    if ended:
        o['ended'] = j['ended']
    else:
        o['until'] = until_words(j, today)
    if j['exercise']:
        o['exercise'] = j['exercise']
    o['written'] = stamp(j['written']) if isinstance(j['written'], datetime.datetime) else j['written']
    if by and j.get('by'):
        o['written_by'] = j['by']
    if not j.get('kind') and not ended:
        o['end_not_readable'] = True
    return o


# ------------------------------------------------------------------ reading and noticing
_HELD = threading.local()


class _Lock:
    """One writer of the Notes tab at a time on this machine (the coach service and the Today page's server). Taken
    again by the same thread, it is already held (adding a note reads and notices under the same lock)."""
    def __enter__(self):
        if getattr(_HELD, 'n', 0):
            _HELD.n += 1
            self.f = None
            return self
        os.makedirs(sheet.STATE, mode=0o700, exist_ok=True)
        self.f = open(sheet._state('notes.lock'), 'w')
        t0 = time.time()
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _HELD.n = 1
                return self
            except BlockingIOError:
                if time.time() - t0 > 60:
                    self.f.close()
                    raise sheet.SheetError('the notes were busy for a minute')
                time.sleep(0.1)

    def __exit__(self, *a):
        _HELD.n -= 1
        if self.f is not None:
            fcntl.flock(self.f, fcntl.LOCK_UN)
            self.f.close()


def read_rows(w):
    """The Notes tab as dicts by header (values as shown), or None when the tab is not made yet."""
    try:
        headers, rows = w.read(TAB)
    except sheet.SheetError as e:
        if 'no such tab' in str(e):
            return None
        raise
    return [dict(zip(headers, r + [''] * (len(headers) - len(r)))) for r in rows], headers


def _num_id(v):
    try:
        return int(float(str(v).strip()))
    except ValueError:
        return 0


class State:
    """The notes as read: every row judged, in the tab's order (rows with a blank Note are skipped)."""
    def __init__(self, judged, today, made, problems):
        self.all = judged
        self.today = today
        self.made = made                 # False: the tab is not there yet
        self.problems = problems         # writes that did not happen (said in the log, tried again at the next read)

    @property
    def live(self):
        return [j for j in self.all if j['live']]

    def ended_within(self, days):
        lo = self.today - datetime.timedelta(days=days - 1) if days > 0 else self.today + datetime.timedelta(1)
        out = [j for j in self.all if not j['live'] and j['ended_on'] is not None and j['ended_on'] >= lo]
        return sorted(out, key=lambda j: j['ended_on'], reverse=True)

    def left_out(self):
        """Typed rows whose Until cannot be read: given as live, and named here as plan rows are."""
        return ['Notes row %d: %s: given as live, end not readable' % (j['row'], j['why_unreadable'])
                for j in self.live if not j['kind']]

    def by_id(self, nid):
        nid = str(nid).strip()
        return [j for j in self.all if j['id'] and j['id'] == nid]


_UNREAD = object()


def load(w, sets_rows, today=None, now=None, notice=True, rows=_UNREAD):
    """The notes, judged. With notice (and a writer), what the server noticed is written: a typed row's blank Written,
    Written by and Id, and the Ended of a note that has ended. A write that fails is logged and tried at the next read;
    the answer does not depend on it. rows: the tab as read_rows gives it (None: no tab), when the caller read it."""
    today = today or sheet.today_here()
    now = now or now_here()
    got = rows if rows is not _UNREAD else (read_rows(w) if w else None)    # None: the tab is not made yet
    if got is None:
        return State([], today, False, [])
    rows_, headers = got
    marks = set_marks(sets_rows)
    problems = []
    if notice and w and any(str(r.get('Note', '')).strip() and not str(r.get('Id', '')).strip() for r in rows_):
        problems += _fill_typed(w, rows_, headers, now)
    judged = []
    for i, r in enumerate(rows_):
        if not str(r.get('Note', '') or '').strip():
            continue
        j = judge(r, marks, today, now, n=i + 2)
        if j['kind'] in ('workout', 'time') and j['written'].date() == today:
            wm = j['written'].hour * 60 + j['written'].minute
            j['before_today_set'] = any(d == today and (m is None or m <= wm) and
                                        (j['kind'] == 'workout' or k == j['key']) for d, m, k in marks)
        judged.append(j)
    if notice and w:
        for j in judged:
            if j['noticed'] and j['id']:
                try:
                    with _Lock():
                        w.update(TAB, {'Id': j['id'], 'Ended': ''}, {'Ended': j['ended']})
                    sheet.log('note %s ended: %s' % (j['id'], j['ended'][12:60]))
                except sheet.SheetError as e:
                    problems.append('the end of note %s was not written (%s)' % (j['id'], e))
                    sheet.log('note %s: its end not written: %s' % (j['id'], e))
    st = State(judged, today, True, problems)
    keep(st)
    return st


def _fill_typed(w, rows_, headers, now):
    """A typed row (a Note with no Id) gets an Id, and Written and Written by where they are blank. Matched on the
    row's whole content as read, so nothing a person typed is written over and a row changed in between is left alone."""
    problems = []
    try:
        with _Lock():
            got = read_rows(w)                       # again, under the lock: another writer may have numbered it
            if got is None:
                return problems
            rows_[:], headers[:] = got[0], got[1]
            top = max([_num_id(r.get('Id')) for r in rows_] + [0])
            missing = [h for h in HEADERS if h not in headers]
            if missing:
                w.ensure({TAB: sheet.TABLES[TAB]})
            for r in rows_:
                if not str(r.get('Note', '')).strip() or str(r.get('Id', '')).strip():
                    continue
                top += 1
                fill = {'Id': top}
                if not str(r.get('Written', '')).strip():
                    fill['Written'] = "'" + stamp(now)
                if not str(r.get('Written by', '')).strip():
                    fill['Written by'] = BY_TAB
                match = {h: r.get(h, '') for h in HEADERS if h in headers}
                n = w.update(TAB, match, fill)
                if n == 1:
                    r.update({k: (v[1:] if isinstance(v, str) and v.startswith("'") else str(v)) for k, v in fill.items()})
                    sheet.log('note %d: a typed row numbered' % top)
                elif n > 1:      # two identical typed rows: both got the number; ending it ends both (said in the log)
                    r.update({k: (v[1:] if isinstance(v, str) and v.startswith("'") else str(v)) for k, v in fill.items()})
                    sheet.log('note %d: %d identical typed rows numbered alike' % (top, n))
                else:
                    top -= 1
    except sheet.SheetError as e:
        problems.append('a typed note was not numbered (%s)' % e)
        sheet.log('typed notes not numbered: %s' % e)
    return problems


# ------------------------------------------------------------------ the copy the Today page shows
def keep(st):
    """The live notes, kept on this machine for the Today page (which asks every few seconds and never waits on
    Google)."""
    live = []
    for j in st.live:
        live.append({'id': j['id'], 'text': j['text'], 'exercise': j['exercise'], 'key': j['key'], 'kind': j['kind'],
                     'date': j['date'].isoformat() if j['date'] else None, 'until': j['until'],
                     'why_unreadable': j['why_unreadable'], 'written': stamp(j['written']),
                     'live_through': j['live_through'].isoformat() if j['live_through'] else None,
                     'before_today_set': j.get('before_today_set', False)})
    try:
        sheet._save(CACHE, {'day': st.today.isoformat(), 'read': int(time.time()), 'live': live})
    except OSError:
        pass


def kept():
    return sheet._load(CACHE, None)


def page_notes(today=None):
    """The live notes for the Today page, from the copy kept here: {'notes': [...], 'read': epoch | None}. A note whose
    last live day has passed since the copy was made is left out at once (the copy is read again in the background)."""
    today = today or sheet.today_here()
    c = kept() or {}
    out = []
    for n in c.get('live') or []:
        lt = n.get('live_through')
        if lt and datetime.date.fromisoformat(lt) < today:
            continue
        if n.get('kind') == 'date' and n.get('date') and datetime.date.fromisoformat(n['date']) < today:
            continue
        j = dict(n)
        if c.get('day') != today.isoformat():
            j['before_today_set'] = False
        out.append({'id': n['id'], 'text': n['text'], 'exercise': n['exercise'], 'key': n['key'],
                    'written': n['written'], 'ends': until_words(j, today)[len('until '):]
                    if until_words(j, today).startswith('until ') else until_words(j, today)})
    return {'notes': out, 'read': c.get('read'), 'day': c.get('day')}


def drop_kept(nid):
    """A note ended here leaves the page's copy at once."""
    c = kept()
    if not c:
        return
    c['live'] = [n for n in c.get('live') or [] if str(n.get('id')) != str(nid)]
    sheet._save(CACHE, c)


# ------------------------------------------------------------------ writing
def clean_text(text):
    if not isinstance(text, str):
        raise NoteError('text must be the note itself, as text.')
    t = re.sub(r'\s+', ' ', text).strip()
    if not t:
        raise NoteError('The note is empty: nothing was written.')
    if len(t) > TEXT_MAX:
        raise NoteError('A note is at most %d letters (this one has %d): say it shorter. Nothing was written.'
                        % (TEXT_MAX, len(t)))
    return t


def clean_by(name):
    n = ''.join(c for c in str(name or '') if 32 <= ord(c) < 127).strip()[:BY_MAX]
    return n or A_COACH


def add(w, text, until, exercise, by, sets_rows, today=None, now=None):
    """Writes one note (a new row). Returns (the note as stored and judged, its item, the state before it)."""
    today = today or sheet.today_here()
    now = now or now_here()
    text = clean_text(text)
    if until is None or (isinstance(until, str) and not until.strip()):
        raise NoteError('until is required: every note needs an end. Nothing was written. ' + ENDS_WORDS)
    if not isinstance(until, str):
        raise NoteError('until must be text. Nothing was written. ' + ENDS_WORDS)
    u = parse_until(until, strict=True)
    if not u:
        raise NoteError('until "%s" cannot be read. Nothing was written. %s' % (until[:40], ENDS_WORDS))
    ex = (exercise or '').strip() if isinstance(exercise, str) else ''
    if u[0] == 'time' and not ex:
        raise NoteError('"next time" needs the exercise the note is about (exercise). Nothing was written. '
                        + ENDS_WORDS)
    if u[0] == 'date':
        if u[1] < today:
            raise NoteError('until %s has already passed (today is %s). Nothing was written.'
                            % (u[1].isoformat(), today.isoformat()))
        if (u[1] - today).days > DATE_MAX_DAYS:
            raise NoteError(
                'until %s is more than 12 weeks ahead (the latest is %s). Nothing was written. A note is working '
                'memory with an end; what holds for longer belongs in "About me": propose it to the user and, if they '
                'agree, save it with set_profile. Or give a nearer date and renew the note then if it still holds.'
                % (u[1].isoformat(), (today + datetime.timedelta(days=DATE_MAX_DAYS)).isoformat()))
    with _Lock():
        st = load(w, sets_rows, today, now, notice=True)
        if len(st.live) >= LIVE_MAX:
            raise NoteError(
                'There are already %d live notes (at most %d). Nothing was written. End one first (end_note with its '
                'id), then add this one. The live notes: %s' % (len(st.live), LIVE_MAX, json.dumps(
                    [{'id': j['id'] or None, 'text': j['text'], 'until': until_words(j, today)} for j in st.live],
                    ensure_ascii=False)))
        nid = max([_num_id(j['id']) for j in st.all] + [0]) + 1
        canon = {'workout': NEXT_WORKOUT, 'time': NEXT_TIME}.get(u[0]) or "'" + u[1].isoformat()
        row = {'Written': "'" + stamp(now), 'Note': sheet.safe_text(text), 'Until': canon, 'Exercise': sheet.safe_text(ex),
               'Ended': '', 'Written by': sheet.safe_text(clean_by(by)), 'Id': nid}
        if not st.made:
            w.ensure({TAB: sheet.TABLES[TAB]})
        if w.append(TAB, [row]) != 1:
            raise sheet.SheetError('the note was not added')
        sheet.log('note %d added (%s)' % (nid, u[0]))
        shown = {k: (v[1:] if isinstance(v, str) and v.startswith("'") else str(v)) for k, v in row.items()}
        j = judge(shown, set_marks(sets_rows), today, now, n=None)
        if j['kind'] in ('workout', 'time'):
            wm = now.hour * 60 + now.minute
            j['before_today_set'] = any(d == today and (m is None or m <= wm) and (j['kind'] == 'workout' or
                                        k == j['key']) for d, m, k in set_marks(sets_rows))
        st.all.append(j)
        keep(st)
    return j, st


def end(w, nid, why, sets_rows, today=None):
    """Ends a live note now. Returns (judged note, already_ended)."""
    today = today or sheet.today_here()
    with _Lock():
        st = load(w, sets_rows, today, notice=True)
        hits = st.by_id(nid)
        if not hits:
            raise NoteError('No note has id %s. Nothing was written. Live notes: %s' % (str(nid)[:12], ', '.join(
                '%s ("%s")' % (j['id'], j['text'][:40]) for j in st.live if j['id']) or 'none'))
        j = hits[0]
        if not j['live']:
            return j, True
        text = '%s: %s' % (today.isoformat(), why)
        n = w.update(TAB, {'Id': j['id'], 'Ended': ''}, {'Ended': text})
        if not n:
            raise NoteError('Note %s was changed in the sheet just now; nothing was written. Read the notes again.'
                            % j['id'])
        sheet.log('note %s ended (%s)' % (j['id'], why.split(':')[0]))
        j['ended'], j['ended_on'], j['live'] = text, today, False
        keep(st)
        drop_kept(j['id'])
    return j, False


def main(argv):
    cmd = argv[0] if argv else 'list'
    if cmd not in ('refresh', 'list'):
        print(__doc__)
        return 2
    w = sheet.writer()
    if not w:
        print('no sheet address yet')
        return 1
    try:
        sets_rows = sheet.read_sets()
        st = load(w, sets_rows)
    except sheet.SheetError as e:
        print('not read: %s' % e)
        return 1
    if cmd == 'list':
        for j in st.live:
            print('%s  %s  [%s]%s' % (j['id'] or '-', j['text'][:80], until_words(j, st.today),
                                      ('  about ' + j['exercise']) if j['exercise'] else ''))
        print('%d live, %d ended in the last %d days' % (len(st.live), len(st.ended_within(ENDED_DAYS)), ENDED_DAYS))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
