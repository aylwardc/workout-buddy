#!/usr/bin/env python3
'Account-local workout log, analysis and background jobs.'


import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import liftfiles  # noqa: E402
import guide  # noqa: E402
import uploads  # noqa: E402

ESP32 = os.path.dirname(HERE)


def _load_sides():
    """lift/replay/sides.py (plain Python): the arithmetic of a set done one side at a time, the same file the replay
    uses, loaded by its path (the replay package itself needs numpy, which this program's Python does not have)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('lift_sides', os.path.join(ESP32, 'lift', 'replay', 'sides.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


SIDES = _load_sides()
LIFT = os.environ.get('LIFT_DIR', os.path.join(ESP32, 'lift'))


LIFT_PY = os.environ.get('LIFT_PY') or os.path.join(ESP32, 'lift', '.venv', 'bin', 'python')
EXPORT = os.path.join(ESP32, 'lift', 'export_expected.py')
CAL = os.path.join(ESP32, 'lift', 'calibration.json')
STATE = os.environ.get('SHEET_STATE', os.path.join(HERE, 'sheet', 'state'))

PLAN_CACHE_S = 30          # the Plan tab is read at most every 30 s (the AI may replace it whole at any moment)
STICK_FRESH_MIN_S = 5
TIMEOUT = 40               # seconds for one call to the sheet's door (Apps Script takes 1 to 5 s)
IN = 0.0254
MAX_PLAN = 64              # rows per day, including warm-ups and changes of weight
LEGACY_PLAN = 16           # a request without an explicit capacity
PLAN_REPLY_BYTES = 16384   # Wi-Fi and Bluefy both enforce this limit
NAME_MAX = 32              # an exercise's name (two lines on the stick's 135-pixel screen)

# ------------------------------------------------------------------ the tables (the one place they are defined)

# lift/replay/data.py REP_CELLS (lift/replay/test_replay.py checks that they agree)

# concentric), not by which way the stick moved: see RENAMED for the names they had before
REP_EXTRA = ['Eccentric (s)', 'Pause after eccentric (s)', 'Pause after concentric (s)', 'Slowest point (% up)',
             'Slowest speed (m/s)', 'Tilt change (deg)', 'Forward-back (cm)', 'Eccentric speed (m/s)',
             'Eccentric peak speed (m/s)', 'Eccentric starts at (s)', 'Eccentric travel (cm)',
             'Eccentric peak at (% travel)', 'Travel after eccentric peak (cm)', 'Eccentric speed note']
# Side and LIFT_AT were added after the first seven replay columns, before the two speeds and the later detail.
# Keep that order on a fresh tab too. The sheet adds a missing column at the end and never moves one.
REP_LOWERING = REP_EXTRA[7:9]
REP_ECCENTRIC_DETAIL = REP_EXTRA[9:]

# out with, as set on the Today page (today.py keeps them; this tab carries them so an AI reading the sheet has the same
# facts). Written whole with the rest of the Exercises tab.
EXERCISE_STICK = ['Stick on', 'Stick from middle (cm)', 'Stick USB end', 'Bar (lb)', 'Plates (lb)']
ONE_SIDE = 'One side at a time'

# them with "Stick on"): which way the stick moves during the concentric, and which half a rep starts with
CONCENTRIC_IS = 'Concentric is'
STARTS_WITH = 'Starts with'
EXERCISE_FACTS = [CONCENTRIC_IS, STARTS_WITH]

EXERCISE_STATE = ['State', 'Counted sets', 'Days', 'Count given']
EXERCISES_OLD = ['Labelled sets', 'Last learned', 'Recordings', 'Held-out check']   # the old learner's (before 12-11)
LIFT_AT = 'Concentric starts at (s)'
CONC_TIME = 'Concentric (s)'
SINCE_LAST = 'Time since last concentric ended (s)'
TABLES = {
    'Sets': dict(
        headers=['Date', 'Time', 'Exercise', 'Weight (lb)', 'Reps', 'Partial reps', 'Best speed (m/s)',
                 'Last speed (m/s)', 'Slowed (%)', 'Limit (%)', 'Past limit at rep', 'Planned reps', 'Seconds', 'Note',
                 'Recording', 'Actual reps', 'Counted by', 'Replay'],


        # only). Written by the replay job alone, cell by cell; rows_for never sends it, so a re-read leaves it alone,
        # and a cell someone typed something else into is never overwritten.
        key=['Recording'], only_if_blank=['Exercise', 'Weight (lb)', 'Actual reps']),
    'Reps': dict(
        headers=['Date', 'Time', 'Exercise', 'Weight (lb)', 'Rep', CONC_TIME, 'Mean speed (m/s)',
                 'Peak speed (m/s)', 'Range (in)', SINCE_LAST, "Slower than set's best (%)",
                 'Note', 'Recording'] + REP_EXTRA[:7] + ['Side', LIFT_AT] + REP_LOWERING + REP_ECCENTRIC_DETAIL,

        # slowest point, tilt change, forward-and-back), written by the replay job alone from the page's own data (one
        # source), cell by cell; rows_for never sends them. A blank number is unknown. A note can be empty.

        # sizes, in time order), blank for an ordinary set.

        # lift, so that the coach can place each rep in the day and measure the rest between sets on the bar.

        # with the other REP_EXTRA cells.
        key=['Recording', 'Rep'], only_if_blank=['Exercise', 'Weight (lb)']),

    # write_program). Plan = one day's workout (Date blank = every day until removed); Program = the standing weekly

    # rows. Variation follows Date and is optional on older sheets.
    'Plan': dict(headers=['Exercise', 'Weight (lb)', 'Sets', 'Reps', 'Limit (%)', 'Note', 'Date', 'Variation'],
                 optional=['Variation']),

    # last, because the door adds a missing column at the right end (ensure, or the first write that carries it).
    'Program': dict(headers=['Day', 'Exercise', 'Weight (lb)', 'Sets', 'Reps', 'Limit (%)', 'Note', 'Progression']),


    # tab had one column, "About me": `sheet.py profile-migrate` moves it (see PROFILE_* below).
    'Profile': dict(headers=['Section', 'Text', 'Changed', 'Ended']),


    # cells that are blank (Written, Written by and Id of a typed row; Ended when a note ends). Nothing is deleted.
    'Notes': dict(headers=['Written', 'Note', 'Until', 'Exercise', 'Ended', 'Written by', 'Id'], key=['Id']),

    # learned it (from how many sets the person said the count of). Typing here changes nothing.

    # at a time (kept with "Stick on"; blank = both sides together).

    # (lift/work/netloop/status.json, read only); "Count given" is how many sets have a count the person gave. They
    # replace the old learner's five columns (EXERCISES_OLD): a tab that still has those is rewritten whole, headers too.
    'Exercises': dict(headers=['Exercise'] + EXERCISE_STATE + EXERCISE_STICK + [ONE_SIDE] + EXERCISE_FACTS),

    # the same words the coach connector uses), so the sheet explains itself to anyone who reads it another way. Last,
    # because the door can only add a tab at the end (Code.gs unchanged).
    'Guide': dict(headers=guide.GUIDE_HEADERS),
}

# new name -> the name it had. The door (AppsScriptDoor) gives an old header to the code under its new name, and writes
# to the old header while the tab has it and not the new one, so a set arriving before, during or after the rename (by
# `sheet.py rename-columns`, or a person retyping a header cell, one column at a time) lands in the right column. A
# tab holding BOTH names of one column is a fault: said by `status` and in the log; the new one is written, the old
# one's cells are still read where the new one's are blank, nothing is dropped.
RENAMED = {
    'Reps': {CONC_TIME: 'Lift time (s)', 'Eccentric (s)': 'Lowering (s)',
             'Pause after eccentric (s)': 'Pause at bottom (s)', 'Pause after concentric (s)': 'Pause at top (s)',
             LIFT_AT: 'Lift starts at (s)', SINCE_LAST: 'Time since last lift ended (s)',
             'Eccentric speed (m/s)': 'Lowering speed (m/s)', 'Eccentric peak speed (m/s)': 'Lowering peak speed (m/s)'},
}
for _t, _m in RENAMED.items():
    TABLES[_t]['renamed'] = _m          # (guide.py says the old name beside each renamed column)
TAB_ORDER = ['Plan', 'Program', 'Sets', 'Reps', 'Profile', 'Notes', 'Exercises', 'Guide']
LEARN_PY = os.path.join(ESP32, 'lift', 'learn.py')
LABELS = os.environ.get('LIFT_LABELS', os.path.join(ESP32, 'lift', 'labels.json'))
PROFILES = os.environ.get('LIFT_PROFILES', os.path.join(ESP32, 'lift', 'profiles'))


# keeps its own state per exercise in lift/work/netloop/status.json: {"bar": {...}, "exercises": {"<name>": {"state":
# "ready" | "learning", "sets": N, "days": [...], ...}}}. Read here only, never written, its code never imported. A file
# missing, half-written or of another shape gives no states (every State blank) and one log line.
NETLOOP_STATUS = os.environ.get('NETLOOP_STATUS', os.path.join(ESP32, 'lift', 'work', 'netloop', 'status.json'))
NETLOOP_STATES = ('ready', 'learning')
_NL = {'sig': None, 'val': None, 'said': None}


def _whole(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def netloop_status(path=None, quiet=False):
    """{"ok": bool, "why": '' or a short reason, "bar": guide's bar with the file's numbers where they are sane,
    "exercises": {ex_key: {"name", "state" ('ready', 'learning' or ''), "sets" (int or ''), "days" (int or '')}}}.
    Kept in memory while the file's time and size are the same. Never raises."""
    p = path or NETLOOP_STATUS
    try:
        stt = os.stat(p)
        sig = (p, stt.st_mtime_ns, stt.st_size)
    except OSError:
        sig = (p, None, None)
    if _NL['sig'] == sig and _NL['val'] is not None:
        return _said(_NL['val'], quiet)
    out = {'ok': False, 'why': '', 'bar': dict(guide.READY_BAR), 'exercises': {}}
    if sig[1] is None:
        out['why'] = 'no net loop state file'
    else:
        try:
            with open(p) as f:
                d = json.load(f)
            if not isinstance(d, dict) or not isinstance(d.get('exercises'), dict):
                raise ValueError('not the shape expected')
            bar = d.get('bar') if isinstance(d.get('bar'), dict) else {}
            for k, (lo, hi) in guide.READY_BAR_RANGE.items():
                if _whole(bar.get(k), lo, hi):
                    out['bar'][k] = bar[k]
            for name, e in d['exercises'].items():
                if not isinstance(name, str) or not name.strip() or not isinstance(e, dict):
                    continue
                days = e.get('days')
                out['exercises'][ex_key(name)] = dict(
                    name=name.strip(), state=e.get('state') if e.get('state') in NETLOOP_STATES else '',
                    sets=e['sets'] if _whole(e.get('sets'), 0, 100000) else '',
                    days=len({str(x) for x in days}) if isinstance(days, list) else '')
            out['ok'] = True
        except (OSError, ValueError, TypeError, AttributeError) as e:
            out = dict(out, exercises={}, why='the net loop state file could not be read (%s)' % (
                'not the shape expected' if 'shape' in str(e) else type(e).__name__))
    _NL['sig'], _NL['val'] = sig, out
    return _said(out, quiet)


def _said(out, quiet):
    """One log line when the net loop's state cannot be read (again only after it could be, or for another reason)."""
    if quiet:
        return out
    if not out['ok'] and _NL['said'] != out['why']:
        _NL['said'] = out['why']
        try:
            log('net loop state: %s; every State on the Exercises tab is blank' % out['why'])
        except OSError:
            pass
    elif out['ok']:
        _NL['said'] = None
    return out


def netloop_state(name):
    """'ready', 'learning' or '' for an exercise's name (matched by ex_key)."""
    return (netloop_status()['exercises'].get(ex_key(name)) or {}).get('state', '')


class SheetError(Exception):
    """A write or read that did not happen. Its text never holds the address."""


# ------------------------------------------------------------------ writers (one small class per destination)
class Writer:
    """What every destination does. `name` is shown in the status; `ident` tells destinations apart in the state
    (a short hash, never the address)."""
    name = 'none'
    ident = ''

    def ensure(self, tables):
        raise NotImplementedError

    def write_set(self, set_row, rep_rows):
        raise NotImplementedError

    def read(self, table):
        """(headers, rows) as shown."""
        raise NotImplementedError

    def update(self, table, match, values):
        """Writes `values` into every row whose `match` columns hold those values; returns how many."""
        raise NotImplementedError

    def replace(self, table, rows):
        """Empties the table below its headers and writes `rows` (by header name)."""
        raise NotImplementedError

    def delete(self, table, match):


        raise NotImplementedError

    def append(self, table, rows):


        raise NotImplementedError

    def set_cells(self, table, rows):
        """Writes the given cells into rows that are ALREADY there (found by the table's key columns, which each row
        carries), many rows in one call. The caller sends only rows it has just read: a row not there would be added."""
        raise NotImplementedError

    def read_many(self, tables):


        raise NotImplementedError

    def rename(self, table, old, new):


        raise NotImplementedError


UNKNOWN = 'unknown action'      # what the sheet's script answers for a call it does not know
HEADS_S = 60                    # a tab's headers, as last seen, are trusted this long before a write asks again
_HEADS = {}                     # (door, table) -> (when seen, headers): shared by every door object of this process


def column_states(table, headers):
    """For each renamed column of `table`: (new, old, state) with state 'new' (only the new name is there), 'old' (only
    the old one: still to be renamed), 'both' (a fault), or 'none' (neither: the new name is added when first written)."""
    out = []
    for new, old in (RENAMED.get(table) or {}).items():
        a, b = new in headers, old in headers
        out.append((new, old, 'both' if a and b else 'new' if a else 'old' if b else 'none'))
    return out


class _HeadCache:
    """One door's view of _HEADS (so a new door object for the same sheet does not ask again within HEADS_S)."""
    def __init__(self, ident):
        self.ident = ident

    def get(self, table):
        return _HEADS.get((self.ident, table))

    def __setitem__(self, table, v):
        _HEADS[(self.ident, table)] = v

    def __getitem__(self, table):
        return _HEADS[(self.ident, table)]

    def pop(self, table, default=None):
        return _HEADS.pop((self.ident, table), default)

    def clear(self):
        for k in [k for k in _HEADS if k[0] == self.ident]:
            del _HEADS[k]


class AppsScriptDoor(Writer):
    """The sheet's own small script (sheet/Code.gs): JSON by POST to one address; Google answers with a redirect to
    the result, which urllib follows (as a GET, as Google wants)."""
    name = 'Google Sheets (Apps Script door)'

    def __init__(self, url, test=False):
        self._url = url
        self.test = test
        self.ident = hashlib.sha256(url.encode()).hexdigest()[:12]
        if test:
            self.name = 'test door on this machine'
        self._heads = _HeadCache(self.ident)   # table -> (when seen, headers as the sheet has them)
        self._faults = set()        # (table, new) already logged as having both names


    def _learn(self, table, headers):
        if table in RENAMED:
            self._heads[table] = (time.time(), list(headers or []))
            for new, old, st in column_states(table, headers or []):
                if st == 'both' and (table, new) not in self._faults:
                    self._faults.add((table, new))
                    log('FAULT: the %s tab has both "%s" and its old name "%s": the new one is written, the old one\'s '
                        'cells are still read where the new one\'s are blank; delete the old column when its cells are '
                        'copied over' % (table, new, old))
                    note_status(column_fault='%s: "%s" and "%s"' % (table, new, old))

    def headers_now(self, table, fresh=False, writing=False):
        """The tab's headers as the sheet has them, asked again when not seen in the last HEADS_S seconds: before a
        write by an "ensure" that adds nothing (the headers only, not the whole tab), else (status, dry runs: never a
        write) by a read."""
        seen = self._heads.get(table)
        if fresh or not seen or time.time() - seen[0] > HEADS_S:
            if writing:
                r = self._call({'action': 'ensure', 'table': table, 'headers': []})
            else:
                r = self._call({'action': 'read', 'table': table})
            self._learn(table, r.get('headers') or [])
        return self._heads[table][1]

    def _send_name(self, table):
        """new name -> the name to send for it now: the old one while the tab has the old and not the new."""
        ren = RENAMED.get(table)
        if not ren:
            return lambda h: h
        olds = {new: old for new, old, st in column_states(table, self.headers_now(table, writing=True)) if st == 'old'}
        return lambda h: olds.get(h, h)

    def _out(self, table, d):
        """A dict by header name (a row, a match, the values to set) with the names the sheet has now."""
        if table not in RENAMED or not d or not any(h in RENAMED[table] for h in d):
            return d
        f = self._send_name(table)
        return {f(h): v for h, v in d.items()}

    def _in(self, table, headers, rows):
        """A tab as read, its old headers given under their new names; where a tab has both names of a column, the
        new column, with each blank cell filled from the old one (nothing dropped)."""
        if table not in RENAMED:
            return headers, rows
        self._learn(table, headers)
        hs = list(headers)
        rows = [list(r) for r in rows]
        for new, old, st in column_states(table, headers):
            i = hs.index(old) if old in hs else None
            if st == 'old':
                hs[i] = new
            elif st == 'both':
                j = hs.index(new)
                for r in rows:
                    if (j >= len(r) or str(r[j]).strip() == '') and i < len(r) and str(r[i]).strip() != '':
                        r.extend([''] * (j + 1 - len(r)))
                        r[j] = r[i]
        return hs, rows

    def _call(self, obj):
        body = json.dumps(obj).encode()
        req = urllib.request.Request(self._url, data=body, headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise SheetError('the door answered HTTP %d' % e.code) from None
        except (urllib.error.URLError, OSError) as e:
            raise SheetError('the door did not answer (%s)' % type(getattr(e, 'reason', e)).__name__) from None
        try:
            out = json.loads(raw.decode('utf-8'))
        except ValueError:
            raise SheetError('the door answered something that is not JSON (%d bytes)' % len(raw)) from None
        if not isinstance(out, dict) or not out.get('ok'):
            err = str(out.get('error', 'refused') if isinstance(out, dict) else 'refused')
            raise SheetError('the door said: ' + err[:120])
        return out

    def ping(self):
        return self._call({'action': 'ping'})

    def ensure(self, tables):
        made = []
        for t in TAB_ORDER:
            if t not in tables:
                continue
            hs = tables[t]['headers']
            # Routine setup (including the first upload) leaves existing plans alone. A write
            # that actually needs Variation ensures Plan by itself, after checking its headers.
            optional = tables[t].get('optional')
            if optional:
                hs = [h for h in hs if h not in optional]
            if t in RENAMED:            # a column the tab still has under its old name is not added again
                try:
                    f = self._send_name(t)
                    hs = [f(h) for h in hs]
                except SheetError as e:
                    if 'no such tab' not in str(e):
                        raise
            if t == 'Profile':
                r0 = self._call({'action': 'ensure', 'table': t, 'headers': []})
                if PROFILE_OLD in (r0.get('headers') or []):
                    made.append('%s%s (old column: sheet.py profile-migrate)' % (t, ' (made)' if r0.get('made') else ''))
                    continue
            if t == 'Exercises':
                r1 = self._call({'action': 'ensure', 'table': t, 'headers': []})
                if any(h in (r1.get('headers') or []) for h in EXERCISES_OLD):
                    made.append('%s (old columns: rewritten whole by the next exercises write)' % t)
                    continue
            q = {'action': 'ensure', 'table': t, 'headers': hs}
            if t == TAB_ORDER[0]:
                q['dropEmpty'] = 'Sheet1'   # the new spreadsheet's empty first tab
            r = self._call(q)
            if optional and r.get('made'):
                self._call(dict(q, headers=optional))
            if t == 'Profile' and r0.get('made'):
                r = dict(r, made=True)
            self._learn(t, r.get('headers') or [])
            made.append('%s%s%s' % (t, ' (made)' if r.get('made') else '',
                                    (' +' + ', '.join(r['added'])) if r.get('added') and not r.get('made') else ''))
        return made

    def write_set(self, set_row, rep_rows):
        s = TABLES['Sets']
        a = self._call({'action': 'upsert', 'table': 'Sets', 'key': s['key'], 'onlyIfBlank': s['only_if_blank'],
                        'rows': [set_row]})
        b = {'added': 0, 'updated': 0}
        if rep_rows:
            r = TABLES['Reps']
            b = self._call({'action': 'upsert', 'table': 'Reps', 'key': r['key'], 'onlyIfBlank': r['only_if_blank'],
                            'rows': [self._out('Reps', x) for x in rep_rows]})
        return {'sets': 'added' if a.get('added') else 'updated' if a.get('updated') else 'skipped',
                'reps_added': b.get('added', 0), 'reps_updated': b.get('updated', 0)}

    def read(self, table):
        r = self._call({'action': 'read', 'table': table})
        return self._in(table, r.get('headers') or [], r.get('rows') or [])

    def update(self, table, match, values):
        return self._call({'action': 'update', 'table': table, 'match': self._out(table, match),
                           'set': self._out(table, values)}).get('updated', 0)

    def replace(self, table, rows):
        return self._call({'action': 'replace', 'table': table,
                           'rows': [self._out(table, x) for x in rows]}).get('rows', 0)

    def delete(self, table, match):
        return self._call({'action': 'delete', 'table': table, 'match': self._out(table, match)}).get('deleted', 0)

    def append(self, table, rows):
        return self._call({'action': 'append', 'table': table, 'key': TABLES[table].get('key', []),
                           'rows': [self._out(table, x) for x in rows]}).get('added', 0)

    def set_cells(self, table, rows):
        r = self._call({'action': 'upsert', 'table': table, 'key': TABLES[table]['key'], 'onlyIfBlank': [],
                        'rows': [self._out(table, x) for x in rows]})
        return r.get('updated', 0)


    # pasted; until then it answers "unknown action", and these raise NotImplementedError (remembered for 10 minutes)
    _unknown = {}

    def _new_call(self, action, q):
        if time.time() - self._unknown.get((self.ident, action), 0) < 600:
            raise NotImplementedError('the sheet\'s script does not know "%s" yet' % action)
        try:
            return self._call(dict(q, action=action))
        except SheetError as e:
            if UNKNOWN in str(e):
                AppsScriptDoor._unknown[(self.ident, action)] = time.time()
                raise NotImplementedError('the sheet\'s script does not know "%s" yet' % action) from None
            raise

    def read_many(self, tables):
        r = self._new_call('readmany', {'tables': list(tables)})
        out = {}
        for t in tables:
            one = (r.get('tabs') or {}).get(t) or {}
            if not one.get('ok'):
                if 'no such tab' in str(one.get('error', '')):
                    continue
                raise SheetError('the door said: ' + str(one.get('error', 'refused'))[:120])
            out[t] = self._in(t, one.get('headers') or [], one.get('rows') or [])
        return out

    def rename(self, table, old, new):
        r = self._new_call('rename', {'table': table, 'from': old, 'to': new})
        self._heads.pop(table, None)
        return {'renamed': bool(r.get('renamed')), 'why': r.get('why', '')}


    def ops(self, operations):


        r = self._new_call('ops', {'ops': list(operations)})
        self._heads.clear()
        return r.get('results') or []

    def script(self):


        r = self.ping()
        return {'version': r.get('version') or '2026-12-03', 'actions': r.get('actions') or [], 'ops': r.get('ops') or []}


class GoogleSheetsWriter(AppsScriptDoor):


    name = 'Google Sheets (direct)'

    def __init__(self, account, client, api=None, token_url=None):


        import sheets_api
        self.test = False
        self.ident = hashlib.sha256(account['sheet'].encode()).hexdigest()[:12]
        self._url = None
        self._heads = _HeadCache(self.ident)
        self._faults = set()
        if account.get('access_token'):
            self._api = sheets_api.Api(account['sheet'], api=api, token_url=token_url,
                                       access_token=account['access_token'], until=account.get('until'))
        else:
            self._api = sheets_api.Api(account['sheet'], account['refresh_token'], client['client_id'],
                                       client['client_secret'], api=api, token_url=token_url)
        self._door = sheets_api.Door(self._api, lock_path=_state('google-%s.lock' % self.ident),
                                     props_path=_state('google-%s-tabs.json' % self.ident))
        self._refused = sheets_api.Refused

    def _call(self, obj):
        try:
            q = as_entered_call(json.loads(json.dumps(obj)))   # what the script would be sent, cells kept their kind
            out = self._door.answer(q)
            out = json.loads(json.dumps(out))
        except self._refused as e:
            raise SheetError('Google: %s' % str(e)[:120]) from None
        if not isinstance(out, dict) or not out.get('ok'):
            err = str(out.get('error', 'refused') if isinstance(out, dict) else 'refused')
            raise SheetError('the door said: ' + err[:120])
        return out


# every cell written to a tester's sheet as if a person had typed it: "001" becomes the number 1, "- squat" a broken
# formula. So the Google writer keeps a text a text where typing would change it, on every write: a leading apostrophe
# (Google keeps the cell as text and does not show the apostrophe; Code.gs's asShown and sheets_api's as_shown take it
# off when matching keys). Numbers, dates and times typed as such stay numbers, dates and times. TEXT_COLUMNS: the
# columns this program always writes as text (a recording's name; the dates the Profile and Notes code writes with an
# apostrophe of its own), so a value read back as shown and written again (a carry-over) keeps that kind too.
TEXT_COLUMNS = {None: ('Recording',), 'Profile': ('Changed', 'Ended'), 'Notes': ('Written', 'Until', 'Ended'),
                'Plan': ('Variation',)}
_NUMBER_LIKE = re.compile(r'^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$')


def as_entered(v, table=None, header=None):
    """A value as it must be sent to Google so the cell holds what was meant (see TEXT_COLUMNS above)."""
    if not isinstance(v, str) or v == '' or v.startswith("'"):
        return v
    if header is not None and (header in TEXT_COLUMNS[None] or header in TEXT_COLUMNS.get(table, ())):
        return "'" + v
    if v[0] in ('=', '+', '@', '\t', '\r'):
        return "'" + v
    if _NUMBER_LIKE.match(v):
        # a number typed as such stays one; one whose leading zeros Google would drop ("001", "-05") is a name: text
        return "'" + v if re.match(r'^\s*[+-]?0\d', v) or v.lstrip()[:1] == '+' else v
    if v[0] == '-':
        return "'" + v
    return v


def as_entered_call(q):
    """One call to the sheet's door (the JSON the script would be sent) with its cell values as_entered. Keys and
    matches are left as they are (they are compared as shown)."""
    t = q.get('table')
    act = q.get('action')
    if act in ('upsert', 'append', 'replace') and isinstance(q.get('rows'), list):
        q['rows'] = [{h: as_entered(v, t, h) for h, v in r.items()} if isinstance(r, dict) else r for r in q['rows']]
    elif act == 'update' and isinstance(q.get('set'), dict):
        q['set'] = {h: as_entered(v, t, h) for h, v in q['set'].items()}
    elif act == 'ops' and isinstance(q.get('ops'), list):
        for o in q['ops']:
            if isinstance(o, dict) and o.get('op') == 'set' and isinstance(o.get('values'), list):
                o['values'] = [[as_entered(x) for x in r] if isinstance(r, list) else r for r in o['values']]
    return q


GOOGLE_API = os.environ.get('SHEET_GOOGLE_API', '')          # tests: a pretend Sheets API; '' = Google's
GOOGLE_TOKEN = os.environ.get('SHEET_GOOGLE_TOKEN', '')      # tests: a pretend token address; '' = Google's


def _google_given():


    tok = os.environ.get('SHEET_GOOGLE_ACCESS', '').strip()
    sid = os.environ.get('SHEET_GOOGLE_SHEET', '').strip()
    if not tok or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', sid):
        return None
    try:
        until = float(os.environ.get('SHEET_GOOGLE_UNTIL', '') or 0) or None
    except ValueError:
        until = None
    return {'sheet': sid, 'access_token': tok, 'until': until}


def _state(name):
    return os.path.join(STATE, name)


def _load(name, default):
    try:
        with open(_state(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(name, obj):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    p = _state(name)
    tmp = p + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            json.dump(obj, f, indent=1)
        os.replace(tmp, p)
    finally:
        os.umask(old)


class Locked:


    def __init__(self, wait=180):
        self.wait = wait

    def __enter__(self):
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        self.f = open(_state('lock'), 'w')
        t0 = time.time()
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.time() - t0 > self.wait:
                    self.f.close()
                    raise SheetError('another sheet.py held the queue for %d seconds' % self.wait)
                time.sleep(0.2)

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def log(text):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    line = '%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text)
    p = _state('sheet.log')
    try:
        if os.path.getsize(p) > 512 * 1024:
            os.replace(p, p + '.1')
    except OSError:
        pass
    old = os.umask(0o077)
    try:
        with open(p, 'a') as f:
            f.write(line)
    finally:
        os.umask(old)


def note_status(**kw):
    st = _load('status.json', {})
    st.update(kw)
    _save('status.json', st)


# ------------------------------------------------------------------ which writer, from the address file
def writer():
    account = _google_given()
    return GoogleSheetsWriter(account, None, api=GOOGLE_API or None) if account else None


def tests_allowed(w):
    return False


def analyse(path, cal=False, exercise=None):


    if not os.path.exists(LIFT_PY) or not os.path.exists(EXPORT):
        return None
    cal = cal and not os.environ.get('SHEET_NO_CAL')
    args = [LIFT_PY, EXPORT, '--one', path] + (['--cal'] if cal else []) + (['--exercise', exercise] if exercise else [])
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=120, cwd=os.path.dirname(EXPORT))
        if r.returncode != 0:
            return None
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def limit_rep(lifts, pct):


    full = [(i, x) for i, x in enumerate(lifts) if not x['partial']]
    if not pct or len(full) < 2:
        return None
    sure = [x['mean'] for _, x in full if x['speed_sure']]
    best = max(sure) if sure else max(x['mean'] for _, x in full)
    if not best > 0:
        return None
    lim = (1 - pct / 100) * best
    for i, x in full:
        if x['mean'] < lim:
            return i
    return None


def _num(x, nd):
    return None if x is None else round(float(x), nd)


def doubt_words(timed, best):


    if not timed or best is None:
        return ''
    b = min(timed, key=lambda x: abs(x['mean'] - best))
    last = timed[-1]
    bad = [w for w, x in (('best', b), ('last', last)) if not x.get('speed_sure', True)]
    if len(bad) == 2 and b is last:
        bad = ['best']
    if not bad:
        return ''
    if len(bad) == 2:
        return "best and last reps' speeds doubtful"
    return "%s rep's speed doubtful" % bad[0] + (' (it is also the last)' if b is last and bad == ['best'] else '')


def doubt_words_of(best_lift, side_best_lift, last_lift):


    bests = [x for x in (best_lift, side_best_lift) if x is not None]
    bad_best = any(not x.get('speed_sure', True) for x in bests)
    bad_last = last_lift is not None and not last_lift.get('speed_sure', True)
    same = last_lift is not None and any(x is last_lift for x in bests)
    if bad_best and bad_last and same:
        bad_last = False
    if bad_best and bad_last:
        return "best and last reps' speeds doubtful"
    if bad_best:
        return "best rep's speed doubtful" + (' (it is also the last)' if same else '')
    if bad_last:
        return "last rep's speed doubtful"
    return ''


#   1. what the person said (a label: the stick's answer block, the Today page, the coach's correct_set, "Actual reps");
#   2. else the plan's reps, from the plan label the recording carries: an ASSUMPTION, never a label (it is never
#      written to labels.json and never teaches);

#      anything"): Reps is blank, "Counted by" says "no count yet", and the set is worth asking. The maths' own count is
#      never a set's count and is never shown to a person or a coach: it is kept only where the machine reads it
#      (maths-counts.json in the state folder: the replay's matching, the label's "counted" field).
# The set's height line and its rep rows then come from lift/replay/closed.py for that count, when the movement shows
# that many repeats clearly (and `sheet.py closed-rows off` was not set); otherwise from the maths, and the Note says so.
# A set with no count gets the rows the maths' reading gives (measurements: closed.py over the reps the maths found,
# as before this build) and the Note says its speeds are doubtful until a count is given.
FROM_PLAN = 'the plan'
YOU_SAID = 'you said'
NO_COUNT = 'no count yet'
UNCLEAR = 'worth asking how many'
NO_COUNT_NOTE = 'no count yet, so speeds doubtful until one is given'
SAID_WHERE = {'on the stick': 'on the stick', 'on the Today page': 'on the Today page',
              'the coach (correct_set)': 'to the coach', 'coach': 'to the coach', 'typed in the sheet': 'in the sheet',
              'sheet.py by hand': 'by hand'}


def closed_rows():
    """The switch: rep rows and speeds from closed.py (on unless `sheet.py closed-rows off` was set)."""
    return not os.path.exists(_state('closed-rows-off'))


def taken_count(lab, lb):
    """(count, source): source 'said' (lab: the label), 'plan' (lb: the file's plan label, when it asked for a number
    of reps), or (None, 'none'): no count yet (the maths' own count is never taken)."""
    n, src, _ = taken_runs(lab, lb)
    return n, src


# counts are counts A SIDE: the plan's n is runs [n, n] (2n lifts, still the plan: an assumption, never a label); a plain
# number a person gives is that many a side; runs given ("7+6") are taken as given. Nothing else changes for it.
def one_sided(exercise):
    """True when a person marked the exercise as done one side at a time (the Today page, the coach, `sheet.py sides`)."""
    if not exercise:
        return False
    try:
        import today
        return today.sides_of(exercise)
    except Exception:  # noqa: BLE001 (never in a set's way)
        return False


def taken_runs(lab, lb, sides=False):


    if lab and lab.get('reps') is not None:
        n = int(lab['reps'])
        if not sides:
            return n, 'said', None
        runs = [int(x) for x in (lab.get('runs') or [])]
        if len(runs) > 1 and sum(runs) == n:
            return n, 'said', runs
        return 2 * n, 'said', [n, n]          # a plain number: that many a side
    if lb and lb.get('reps'):
        n = int(lb['reps'])
        return (2 * n, 'plan', [n, n]) if sides else (n, 'plan', None)
    return None, 'none', None


def a_side_words(runs):
    """"7 a side" for [7, 7]; "7+6" for runs that differ."""
    runs = [int(x) for x in runs or []]
    if len(runs) == 2 and runs[0] == runs[1]:
        return '%d a side' % runs[0]
    return '+'.join(str(x) for x in runs)


SIDES_WORDS = 'one side at a time'


def row_sides(row):
    """The runs a Sets row was counted with, a side each, read back from its "Counted by" (written by count_words for an
    exercise done one side at a time: "the plan: 7 a side", "you said 7 a side (on the stick)", "you said 7+6 (to the
    coach), one side at a time"), or None for an ordinary set. The row, not today's setting, says what its rows are."""
    cb = _bare_counted(row.get('Counted by') if isinstance(row, dict) else row)
    m = re.match(r'^(?:%s: |%s )(\d{1,3}) a side\b' % (FROM_PLAN, YOU_SAID), cb)
    if m:
        return [int(m.group(1))] * 2
    m = re.match(r'^%s (\d{1,3}(?:\+\d{1,3})+)\b.*, %s' % (YOU_SAID, SIDES_WORDS), cb)
    if m:
        return [int(x) for x in m.group(1).split('+')]
    return None


def count_source(counted_by):


    cb = str(counted_by or '')
    if YOU_SAID in cb:
        return 'said'
    if re.search(r'(^|: )%s\b' % FROM_PLAN, cb):
        return 'plan'
    return 'none'


# machine: the replay's matching of a reading to the row, and the label's "counted" field (the old learner reads it).
# Never put into a sheet cell, a page, a coach answer or a log line a person reads. Written under the sheet's lock
# when a set's row is written (the queue) or written again (reread_one); one file per state folder (a tester's jobs
# have their own).
MATHS_FILE = 'maths-counts.json'
_MATHS_SEEN = {}            # recording -> the maths' count from the last rows_for, until its row is written


def keep_maths_count(rec):
    """After rows_for's row for `rec` was written: keep the maths' count it found (nothing when it found none)."""
    if rec not in _MATHS_SEEN:
        return
    n = _MATHS_SEEN.pop(rec)
    kept = _load(MATHS_FILE, {})
    if not isinstance(kept, dict):
        kept = {}
    if kept.get(rec) != n:
        if n is None:
            kept.pop(rec, None)
        else:
            kept[rec] = n
        _save(MATHS_FILE, kept)


def stored_maths_count(rec):
    """The maths' count kept for a recording (keep_maths_count), or None."""
    v = _load(MATHS_FILE, {}).get(str(rec or '')) if rec else None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def maths_count(row):


    n = stored_maths_count(row.get('Recording'))
    if n is not None:
        return n
    m = re.search(r'the maths counted (\d+)', str(row.get('Counted by') or ''))
    if m:
        return int(m.group(1))
    try:
        return int(float(str(row.get('Reps', '')).strip()))
    except ValueError:
        return None


def unclear(row):
    """True when the row's count could not be found in the movement (its Note says so): then it is worth asking."""
    return 'does not show' in str(row.get('Note') or '') and UNCLEAR in str(row.get('Note') or '')


def has_count(row):


    if str(row.get('Actual reps') or '').strip():
        return True
    return count_source(row.get('Counted by')) in ('said', 'plan') and bool(str(row.get('Reps') or '').strip())


def worth_asking(row):
    """One question ("how many did you do?") is worth it for a Sets row: nothing was said, and either the set has no
    count (no plan count either), or the movement does not show the plan's count clearly. A count from the plan is
    otherwise an assumption, not a question. The Today page and the coach ask by this rule; no number is suggested."""
    if str(row.get('Actual reps') or '').strip():
        return False
    if count_source(row.get('Counted by')) == 'said':
        return False
    return not has_count(row) or unclear(row)


def analyse_set(path, n=None, cal=False, exercise=None):
    """(maths, closed) for one file: the maths' result (export_expected.py --one's shape, or None) and closed.py's for
    the count n (None: the maths' own count), as {why} when it could not be found. One run of the lift folder's
    Python reads the recording once for both; if that fails, the maths alone as before."""
    if os.path.exists(LIFT_PY):
        args = [LIFT_PY, '-m', 'replay.closed', '--one', path] + ([str(int(n))] if n is not None else []) + \
               (['--cal'] if cal else []) + (['--exercise', exercise] if exercise else [])
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=180, cwd=os.path.dirname(EXPORT))
            if r.returncode == 0:
                o = json.loads(r.stdout.strip().splitlines()[-1])
                if isinstance(o, dict) and isinstance(o.get('maths'), dict) and isinstance(o.get('closed'), dict):
                    return o['maths'], o['closed']
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            pass
    return analyse(path, cal, exercise), dict(why='the height could not be worked out')


def count_words(source, n, lab=None, runs=None):


    if source == 'said':
        where = SAID_WHERE.get((lab or {}).get('source'), '')
        w = ' (%s)' % where if where else ''
        if runs:
            a_side = a_side_words(runs)
            if 'a side' in a_side:
                return '%s %s%s' % (YOU_SAID, a_side, w)
            return '%s %s%s, %s' % (YOU_SAID, a_side, w, SIDES_WORDS)
        return '%s %s%s' % (YOU_SAID, runs_text(lab) if lab else n, w)
    if source == 'plan':
        return FROM_PLAN + (': ' + a_side_words(runs) if runs else '')
    return NO_COUNT


# The only thing anyone is asked is "how many did you do?". An answer (the coach's correct_set(reps=), or "Actual reps"
# typed in the Sets tab) is a labelled set: lift/labels.json (learn.py's file; private), then learn.py makes or improves
# that exercise's profile from ALL its labelled sets, and the set's own rows are counted again. Other sets of that
# exercise are reread only by the manual reread command or an explicit manual label with auto-reread enabled.
def ex_key(name):
    return '-'.join(re.findall(r'[a-z0-9]+', (name or '').lower()))[:60]


guide.use_bar(netloop_status(quiet=True)['bar'])


def load_labels():
    try:
        with open(LABELS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def parse_reps(text):
    """"7+7", "14" or 14 -> (14, [7, 7]); anything else -> (None, None). (As learn.parse_reps.)"""
    if isinstance(text, bool):
        return None, None
    if isinstance(text, (int, float)):
        return (int(text), [int(text)]) if 0 <= text <= 200 and int(text) == text else (None, None)
    t = str(text or '').strip().replace(' ', '')
    if not re.fullmatch(r'\d{1,3}(\+\d{1,3}){0,9}', t):
        return None, None
    runs = [int(x) for x in t.split('+')]
    return (sum(runs), runs) if sum(runs) <= 200 else (None, None)


def runs_text(lab):
    return '+'.join(str(x) for x in lab['runs']) if lab.get('runs') and len(lab['runs']) > 1 else lab.get('reps', '')


def label_epoch(lab):
    """When a label was given (seconds since 1970): its at_epoch, else its "at" (minutes), else 0."""
    if lab.get('at_epoch'):
        return float(lab['at_epoch'])
    try:
        return time.mktime(time.strptime(lab.get('at', ''), '%Y-%m-%d %H:%M'))
    except (ValueError, TypeError):
        return 0.0


@contextlib.contextmanager
def _locked_labels():
    """Serialize local read-modify-write only. Today must never wait here on a sheet call."""
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    with open(_state('labels.lock'), 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(LABELS) as f:
                labels = json.load(f)
        except FileNotFoundError:
            labels = {}
        if not isinstance(labels, dict):
            raise ValueError('invalid saved answers')
        yield labels


def _save_labels(labels):
    os.makedirs(os.path.dirname(LABELS), mode=0o700, exist_ok=True)
    tmp = LABELS + '.tmp'
    old = os.umask(0o077)
    try:
        with open(tmp, 'w') as f:
            json.dump(labels, f, indent=1)
        os.replace(tmp, LABELS)
    finally:
        os.umask(old)


def _send_answer(w, rec, lab):
    """Called under the sheet lock, with no local label lock across the remote call."""
    if load_labels().get(rec) != lab:
        return False
    if w.update('Sets', {'Recording': rec}, {'Actual reps': runs_text(lab)}) != 1:
        return False
    with _locked_labels() as labels:
        if labels.get(rec) == lab and lab.get('pending_sheet'):
            del labels[rec]['pending_sheet']
            _save_labels(labels)
    return True


def write_label(recording, reps, exercise, source, at=None, **extra):


    with _locked_labels() as labels:
        return _write_label(labels, recording, reps, exercise, source, at, **extra)


def _write_label(labels, recording, reps, exercise, source, at=None, **extra):
    n, runs = parse_reps(reps)
    if n is None:
        raise ValueError('reps must be a whole number such as 7, or runs such as 7+7')
    old = labels.get(recording)
    if old and source == 'on the stick':
        # Recheck after acquiring the label lock. An earlier worker may
        # have read its binary before another upload or a page correction.
        prior = label_epoch(old)
        if not extra.get('answered_at') or not prior or extra['answered_at'] <= prior:
            return None
    ex = exercise or (old or {}).get('exercise', '')
    if len(runs) == 1 and one_sided(ex):

        # the label carries its runs, so the learner is taught the whole recording's count
        if 2 * n > 200:
            raise ValueError('reps must be at most 100 a side')
        n, runs = 2 * n, [n, n]
    at = at or time.time()
    lab = dict(reps=n, runs=runs, exercise=ex, source=source,
               at=time.strftime('%Y-%m-%d %H:%M', time.localtime(at)), at_epoch=round(at, 1))
    lab.update({k: v for k, v in extra.items() if v is not None})
    if old and (old.get('reps') != n or (len(runs) > 1 and old.get('runs') != runs)):
        lab['replaced'] = '%s (%s, %s)' % (runs_text(old), old.get('source', '?'), old.get('at', '?'))
    elif old and old.get('replaced'):
        lab['replaced'] = old['replaced']
    labels[recording] = lab
    _save_labels(labels)
    return labels[recording]


def learn_cmd(*args, timeout=600):


    if os.environ.get('SHEET_NO_LEARNER'):
        return False, 'learning is off here'
    if not os.path.exists(LIFT_PY) or not os.path.exists(LEARN_PY):
        return False, 'learn.py is not here'
    try:
        r = subprocess.run([LIFT_PY, LEARN_PY] + list(args), capture_output=True, text=True, timeout=timeout,
                           cwd=os.path.dirname(LEARN_PY))
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, type(e).__name__


def recorded_exercises():


    import today
    gone = deleted_sets()
    by_rec = {}
    for f in today._days_files():
        d = today._read(os.path.join(today.TODAY_DIR, 'days', f), {}) or {}
        for rec, v in (d.get('sets') or {}).items():
            by_rec[rec] = str(((v or {}).get('row') or {}).get('Exercise') or '')
    for rec, s in today.summaries().items():
        lab = s.get('labels') or {}
        if 'exercise' in lab:
            by_rec[rec] = str(lab.get('exercise') or '')
    out = {}
    for rec, nm in sorted(by_rec.items()):
        if rec not in gone and nm.strip() and ex_key(nm):
            out.setdefault(ex_key(nm), nm.strip())
    return out


def planned_exercises():

    out = {}
    raw = _load('plan.json', None) or {}
    for t in ('Plan', 'Program'):
        tab = (raw.get('tabs') or {}).get(t) or {}
        ci = _cols(tab.get('headers') or [])
        if ci.get('ex') is None:
            continue
        for row in tab.get('rows') or []:
            nm = _ascii(str(_cell(row, ci['ex']) or '')).strip()
            if nm and ex_key(nm):
                out.setdefault(ex_key(nm), nm)
    return out


def exercise_rows():


    nl = netloop_status()
    labels = load_labels()
    gone = deleted_sets()
    given = {}
    for rec, lab in labels.items():
        if rec in gone or not isinstance(lab, dict) or not lab.get('exercise') or lab.get('reps') in (None, ''):
            continue
        given[ex_key(lab['exercise'])] = given.get(ex_key(lab['exercise']), 0) + 1
    sources = [planned_exercises()]
    try:
        sources.append(recorded_exercises())
    except Exception as e:  # noqa: BLE001  (a row is never lost to the Today page's copies; said in the log)
        log('Exercises: recorded sets not read (%s)' % type(e).__name__)
    sources.append({k: e['name'] for k, e in nl['exercises'].items()})
    sources.append({ex_key(lab['exercise']): str(lab['exercise']).strip() for rec, lab in labels.items()
                    if rec not in gone and isinstance(lab, dict) and lab.get('exercise')})
    try:
        import today
        named = {k: e.get('name') for k, e in today.settings()['exercises'].items() if e.get('name')}
    except Exception:  # noqa: BLE001
        named = {}
    names = {}
    for src in sources:
        for k, nm in src.items():
            if k and k not in names:
                names[k] = named.get(k) or nm
    rows = []
    for k, nm in sorted(names.items()):
        e = nl['exercises'].get(k) or {}
        if nl['ok']:
            st, n, days = e.get('state', ''), e.get('sets', 0) if e else 0, e.get('days', 0) if e else 0
        else:
            st, n, days = '', '', ''
        rows.append({'Exercise': nm, 'State': st, 'Counted sets': n, 'Days': days, 'Count given': given.get(k, 0)})
    return _with_stick(rows)


def _with_stick(rows):


    try:
        import today
        st = today.settings()
    except Exception:  # noqa: BLE001
        return [dict(r, **{h: '' for h in EXERCISE_STICK + [ONE_SIDE] + EXERCISE_FACTS}) for r in rows]
    plates = ', '.join('%g' % p for p in st['plates'])
    for r in rows:
        e = st['exercises'].get(ex_key(r['Exercise'])) or {}
        on = e.get('on', '') if e.get('on') in today.ON_VALUES else ''
        r['Stick on'] = on
        r['Stick from middle (cm)'] = e.get('cm', '') if on == 'bar' else ''
        r['Stick USB end'] = e.get('usb', '') if on == 'bar' else ''
        r['Bar (lb)'] = '%g' % st['bar_lb'] if on in ('bar', '') else ''
        r['Plates (lb)'] = plates
        r[ONE_SIDE] = 'yes' if e.get('sides') else ''

        r[CONCENTRIC_IS] = e.get('concentric', '') if e.get('concentric') in today.CONCENTRIC else ''
        r[STARTS_WITH] = e.get('starts', '') if e.get('starts') in today.STARTS else ''
    return rows


def profiles_for_stick():


    sys.path.insert(0, os.path.join(ESP32, 'lift'))
    import profile_wire
    out = []
    if os.path.isdir(PROFILES):
        for f in sorted(os.listdir(PROFILES)):
            if not f.endswith('.json'):
                continue
            try:
                p = json.load(open(os.path.join(PROFILES, f)))
                if p.get('use'):
                    out.append(profile_wire.encode(p).hex())
            except (OSError, ValueError, KeyError, TypeError):
                pass
    return {'profiles': out, 'version': 1}


# compares a hash of the rows (and headers) with the one last written to this sheet (state/exercises-sync.json: the
# sheet's short id, the hash, when; no words of the person's) and writes only when they differ. Run in the background
# (`sheet.py exercises-sync`) after a Today page change to an exercise's settings and after a set arrives, and every
# EXERCISES_SYNC_S by server.py's worker loop (it wakes every 20 s), so a change of the net loop's state or a new
# exercise in the plan reaches the tab within about ten minutes.
EXERCISES_SYNC_S = 10 * 60


def _col_letters(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def exercises_rewrite_ops(old_headers, old_rows, rows):


    hs = TABLES['Exercises']['headers']
    width = max([len(old_headers)] + [len(r) for r in old_rows] + [1])
    values = [list(hs)] + [['' if r.get(h) is None else r.get(h, '') for h in hs] for r in rows]
    return [{'op': 'clear', 'table': 'Exercises', 'a1': 'A1:%s%d' % (_col_letters(width), len(old_rows) + 1)},
            {'op': 'set', 'table': 'Exercises', 'a1': 'A1', 'values': values},
            {'op': 'format', 'table': 'Exercises', 'a1': 'A1:%s1' % _col_letters(len(hs)), 'bold': True}]


def _put_exercises(w, rows):


    hs = TABLES['Exercises']['headers']
    try:
        have, old = w.read('Exercises')
    except SheetError as e:
        if 'no such tab' not in str(e):
            raise
        have, old = [], []
    have = [str(h) for h in have]
    while have and not have[-1].strip():
        have.pop()
    if not have:
        w.ensure({'Exercises': TABLES['Exercises']})
    elif have != hs:
        try:
            w.ops(exercises_rewrite_ops(have, old, rows))
            log('Exercises tab: its columns rewritten (%d were there, %d now)' % (len(have), len(hs)))
            return
        except (NotImplementedError, AttributeError):
            log('Exercises tab: the sheet\'s script cannot rewrite its header row; the new columns are added at its '
                'right end')
    w.replace('Exercises', rows)


def _rows_hash(rows):
    return hashlib.sha256(json.dumps([TABLES['Exercises']['headers'], rows], sort_keys=True, default=str).encode()
                          ).hexdigest()[:16]


class _SyncLock:
    """One Exercises write at a time (each worked out again inside, so the last one written is the newest)."""
    def __enter__(self):
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        self.f = open(_state('exercises-sync.lock'), 'a')
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def write_exercises():
    """The Exercises tab written whole now (raises SheetError), the hash remembered for exercises_sync."""
    w = _need()
    with _SyncLock():
        rows = exercise_rows()
        _put_exercises(w, rows)
        _save('exercises-sync.json', dict(writer=w.ident, hash=_rows_hash(rows), at=int(time.time()), rows=len(rows)))
    return rows


def exercises_sync(force=False):
    """The Exercises tab written when its rows would change (or force): 'written', 'unchanged', 'no sheet address' or
    'not written: why'. Never raises; one log line when it writes or fails."""
    try:
        w = writer()
        if not w:
            return 'no sheet address'
        with _SyncLock():
            rows = exercise_rows()
            h = _rows_hash(rows)
            st = _load('exercises-sync.json', {})
            if not force and st.get('writer') == w.ident and st.get('hash') == h:
                return 'unchanged'
            _put_exercises(w, rows)
            _save('exercises-sync.json', dict(writer=w.ident, hash=h, at=int(time.time()), rows=len(rows)))
        log('Exercises tab written (%d rows, changed)' % len(rows))
        return 'written'
    except SheetError as e:
        why = str(e)[:120]
    except Exception as e:  # noqa: BLE001  (never into the caller)
        why = type(e).__name__
    try:
        log('Exercises tab not written: %s' % why)
    except OSError:
        pass
    return 'not written: %s' % why


def spawn_exercises_sync():
    """exercises_sync in the background (never waits, never fails the caller); off with SHEET_NO_SYNC, as learn-sync."""
    if not os.environ.get('SHEET_NO_SYNC'):
        spawn('exercises-sync')


def guide_rows():
    """(rows, version) of the Guide tab: every tab and column of TABLES explained (guide.py)."""
    return guide.guide_rows(TABLES, TAB_ORDER)


def sync_guide(w, write=True):


    rows, v = guide_rows()
    try:
        _, have = w.read('Guide')
    except SheetError as e:
        if 'no such tab' not in str(e):
            raise
        have = []
    if guide.version_in(have) == v and len(have) == len(rows):
        note_status(guide='%s:%s' % (w.ident, v))
        return 'unchanged'
    if not write:
        return 'differs'
    w.ensure({'Guide': TABLES['Guide']})
    w.replace('Guide', rows)
    note_status(guide='%s:%s' % (w.ident, v))
    log('Guide tab written (version %s, %d rows)' % (v, len(rows)))
    return 'written'


def auto_reread():
    return os.path.exists(_state('auto-reread'))


def reread_one(recording, exercise=None, why='re-read'):
    """Counts one recording again (its exercise's learned profile, if any) and writes its Sets row and Reps rows in place.
    What a person typed (Exercise, Weight, Actual reps) is never overwritten; what was said in the Note stays. A rep row
    the new count no longer has is kept (rows cannot be deleted one by one) and marked "not a rep (re-read)" with its
    numbers blanked. Returns a short line."""
    w = _need()
    path = next((p for p in (recording, os.path.join(LIFT, recording + '.bin'),
                             os.path.join(LIFT, 'fixtures', recording + '.bin'),
                             os.path.join(os.environ.get('LIFT_DIR', LIFT), recording + '.bin')) if os.path.isfile(p)), None)
    if not path:
        return '%s: its recording is not on the service' % recording
    rec = os.path.splitext(os.path.basename(path))[0]
    if is_deleted(rec):
        return '%s: deleted, left out (`sheet.py restore %s` puts it back)' % (rec, rec)
    srows = [r for r in read_table('Sets') if r.get('Recording') == rec]
    if not srows:
        return '%s: not in the sheet' % rec
    row = srows[0]
    ex = exercise or row.get('Exercise') or None
    try:
        wt = float(row['Weight (lb)']) if str(row.get('Weight (lb)', '')).strip() else None
    except ValueError:
        wt = None
    srow, rrows = rows_for(path, rec, ex or '', wt, setup_row=row)
    _, said = split_note(row.get('Note', ''))
    if said:
        srow['Note'] = safe_text((srow['Note'] + ' | ' + SAID + said) if srow['Note'] else SAID + said)
    srow['Counted by'] = ('%s %s: %s' % (why, time.strftime('%Y-%m-%d'), srow['Counted by'] or NO_COUNT)).strip()
    for k in ('Exercise', 'Weight (lb)'):
        if str(row.get(k, '')).strip():
            srow[k] = row[k]                  # (the door keeps them anyway: onlyIfBlank)
            for rr in rrows:
                rr[k] = row[k]
    if str(row.get('Actual reps', '')).strip():
        srow['Actual reps'] = row['Actual reps']
    w.write_set(srow, rrows)
    keep_maths_count(rec)
    old = [r for r in read_table('Reps') if r.get('Recording') == rec]
    n_new = len(rrows)
    gone = 0
    for r in old:
        try:
            k = int(str(r.get('Rep', '')).strip() or 0)
        except ValueError:
            continue
        if k > n_new and r.get('Note') != 'not a rep (re-read)':
            w.update('Reps', {'Recording': rec, 'Rep': r['Rep']},
                     dict({'Note': 'not a rep (re-read)', CONC_TIME: '', 'Mean speed (m/s)': '', 'Peak speed (m/s)': '',
                           'Range (in)': '', SINCE_LAST: '', "Slower than set's best (%)": ''},
                          **{h: '' for h in REP_EXTRA + ['Side', LIFT_AT] if h in r}))
            gone += 1

    # cannot: the rows stay marked, and the coach's get_reps leaves them out)
    if gone or any(r.get('Note') == 'not a rep (re-read)' for r in old):
        try:
            removed = w.delete('Reps', {'Recording': rec, 'Note': 'not a rep (re-read)'})
            if removed:
                log('%s: %d rep row%s that are no longer reps removed' % (rec, removed, '' if removed == 1 else 's'))
        except (SheetError, NotImplementedError) as e:
            log('%s: rows marked "not a rep" not removed (%s)' % (rec, e))
    log('%s %s: %s reps (was %s)%s' % (rec, why, srow['Reps'], row.get('Reps'), ', %d rep rows marked "not a rep"' % gone
                                      if gone else ''))
    spawn_replay()                 # the replay made again from the re-read row (background, after the lock is free)
    return '%s: %s reps (was %s), %s%s' % (rec, srow['Reps'], row.get('Reps'), srow['Counted by'],
                                          ', %d rep rows marked "not a rep"' % gone if gone else '')


RECOUNT_KEYS = ('Reps', 'Partial reps', 'Best speed (m/s)', 'Last speed (m/s)', 'Slowed (%)', 'Past limit at rep',
                'Counted by')


def _bare_counted(cb):

    return re.sub(r'^[a-z][a-z -]*\d{4}-\d{2}-\d{2}: ', '', str(cb or '').strip())


def recount(write=False, only=None):


    sets_rows = live(read_table('Sets'))
    reps_rows = read_table('Reps') if not write else []
    lines, changed = [], 0
    for row in sets_rows:
        rec = row.get('Recording')
        if not rec or (only and not rec.startswith(only)):
            continue
        path = recording_path(rec)
        if not path:
            lines.append('%s: its recording is not on the service' % rec)
            continue
        if write:
            with Locked():
                lines.append(reread_one(rec, row.get('Exercise') or None, 'recounted'))
            continue
        try:
            wt = float(row['Weight (lb)']) if str(row.get('Weight (lb)', '')).strip() else None
        except ValueError:
            wt = None
        srow, rrows = rows_for(path, rec, row.get('Exercise') or '', wt, setup_row=row)
        diffs = []
        for k in RECOUNT_KEYS:
            old = _bare_counted(row.get(k)) if k == 'Counted by' else row.get(k, '')
            if not _cell_same(old, srow.get(k, '')):
                diffs.append('%s "%s" -> "%s"' % (k, old, srow.get(k, '')))
        base, _ = split_note(row.get('Note', ''))
        if not _cell_same(base, srow.get('Note', '')):
            diffs.append('Note "%s" -> "%s"' % (base, srow.get('Note', '')))
        old_r = [r for r in reps_rows if r.get('Recording') == rec and r.get('Note') != 'not a rep (re-read)']
        rng = lambda rr: ','.join(str(r.get('Range (in)', '')) for r in rr)
        if len(old_r) != len(rrows) or any(not _cell_same(a.get('Range (in)'), b.get('Range (in)')) or
                                           not _cell_same(a.get('Mean speed (m/s)'), b.get('Mean speed (m/s)'))
                                           for a, b in zip(old_r, rrows)):
            diffs.append('rep rows %d -> %d; range in [%s] -> [%s]; mean m/s [%s] -> [%s]' % (
                len(old_r), len(rrows), rng(old_r), rng(rrows),
                ','.join(str(r.get('Mean speed (m/s)', '')) for r in old_r),
                ','.join(str(r.get('Mean speed (m/s)', '')) for r in rrows)))

        side = lambda rr: ','.join(str(r.get('Side', '')) for r in rr)  # noqa: E731
        slower = lambda rr: ','.join(str(r.get("Slower than set's best (%)", '')) for r in rr)  # noqa: E731
        if len(old_r) == len(rrows) and side(old_r) != side(rrows):
            diffs.append('rep sides [%s] -> [%s]' % (side(old_r), side(rrows)))
        if len(old_r) == len(rrows) and any(not _cell_same(a.get("Slower than set's best (%)"),
                                                           b.get("Slower than set's best (%)"))
                                            for a, b in zip(old_r, rrows)):
            diffs.append("slower than best %% [%s] -> [%s]" % (slower(old_r), slower(rrows)))
        if diffs:
            changed += 1
            lines.append('%s %s %s: %s' % (rec, row.get('Date', ''), row.get('Exercise', '') or '-', '; '.join(diffs)))
        else:
            lines.append('%s: unchanged' % rec)
    if not write:
        lines.append('(dry run: nothing written; %d of %d sets would change)' % (changed, len(sets_rows)))
    return lines


def learn_from(recording, manual=False):
    """The work behind an answer (run in the background, `sheet.py learn-from REC`): learn the set's exercise from all
    its labelled sets, count this set again in the sheet, refresh the Exercises tab; only a manual CLI label may opt into
    historical rereads. Interactive corrections never rewrite other sets."""
    lab = load_labels().get(recording)
    if not lab:
        return '%s: no true count known' % recording
    lines = []
    if lab.get('exercise'):
        ok, out = learn_cmd('learn', lab['exercise'])
        lines.append(out.splitlines()[-1] if out else ('learned' if ok else 'learn.py failed'))
        log('learned "%s" from %s: %s' % (lab['exercise'], recording, 'ok' if ok else 'FAILED'))
    with Locked():
        lines.append(reread_one(recording, lab.get('exercise') or None, 'labelled'))
        if manual and lab.get('exercise') and auto_reread() and not os.environ.get('SHEET_NO_LEARNER'):
            for rec in [r.get('Recording') for r in live(read_table('Sets'))
                        if ex_key(r.get('Exercise')) == ex_key(lab['exercise']) and r.get('Recording') != recording]:
                lines.append(reread_one(rec, lab['exercise'], 're-read after learning'))
        try:
            write_exercises()
        except SheetError as e:
            lines.append('Exercises tab not written: %s' % e)
    return '\n'.join(lines)


def label_set(recording, reps, exercise=None, source='coach', background=True):
    """An answer to "how many did you do?" for a set in the sheet: the label is kept, "Actual reps" is written on the
    set's row at once, and the learning (learn_from) runs in the background (it takes 10 to 60 s). Returns the label."""
    w = _need()
    if is_deleted(recording):
        raise ValueError('%s is deleted: put it back first (sheet.py restore)' % recording)
    hit = [r for r in read_table('Sets') if r.get('Recording') == recording]
    if len(hit) > 1:
        raise ValueError('repeated recording ID, answer not written')
    if not exercise:
        exercise = (hit[0].get('Exercise') if hit else '') or ''
    counted = maths_count(hit[0]) if hit else None
    lab = write_label(recording, reps, exercise, source, counted=counted, pending_sheet=True)
    with Locked():
        _send_answer(w, recording, lab)
    if background:
        spawn('learn-from', recording)
    return lab


# each kind runs for the person: one that finds another running leaves a mark (its arguments, one JSON line in
# state/bg-KIND.again) and ends, and the running one goes round once more for every mark it finds.
ONE_AT_A_TIME = ('exercises-sync', 'deleted-sync')


def _bg_lock(kind):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    return os.open(_state('bg-%s.lock' % kind), os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)


def _bg_held(fd):
    """True when another process holds this kind's turn; else False, with the turn now held by this one."""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError:
        return True


def _bg_mark(kind, args):
    fd = os.open(_state('bg-%s.again' % kind), os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0),
                 0o600)
    try:
        os.write(fd, (json.dumps([str(a) for a in args]) + '\n').encode('utf-8'))
    finally:
        os.close(fd)


def _bg_marks(kind):
    """The arguments of every mark left since the last look (and the marks taken away), or []."""
    p = _state('bg-%s.again' % kind)
    taken = '%s.%d' % (p, os.getpid())
    try:
        os.rename(p, taken)
    except OSError:
        return []
    try:
        with open(taken, encoding='utf-8') as f:
            lines = f.read().splitlines()
    finally:
        os.remove(taken)
    out = []
    for line in lines:
        try:
            a = json.loads(line)
        except ValueError:
            continue
        if isinstance(a, list) and all(isinstance(x, str) for x in a):
            out.append(a)
    return out or [[]]


def one_at_a_time(kind, args, fn):
    """fn(list of argument lists) run now, then again for the marks others left meanwhile; or, when another process
    runs this kind already, a mark left for it. Without SHEET_BG_ONE: fn([args]) and nothing else."""
    if not os.environ.get('SHEET_BG_ONE'):
        return fn([list(args)])
    fd = _bg_lock(kind)
    try:
        if _bg_held(fd):
            _bg_mark(kind, args)
            return None
        batches = [list(args)] + [a for a in _bg_marks(kind) if a]
        while True:
            fn(batches)
            batches = _bg_marks(kind)
            if batches:
                continue
            fcntl.flock(fd, fcntl.LOCK_UN)
            # a mark left after the look and before the turn was let go: take the turn again, unless another has
            if not os.path.exists(_state('bg-%s.again' % kind)) or _bg_held(fd):
                return None
            batches = _bg_marks(kind)
            if not batches:
                return None
    finally:
        os.close(fd)


def spawn(*args):
    """This program in the background with these arguments (never waits, never fails the caller)."""
    import threading
    if os.environ.get('SHEET_BG_ONE') and args and args[0] in ONE_AT_A_TIME:
        try:                        # one of this kind already running: a mark for it, no new process
            fd = _bg_lock(args[0])
            try:
                if _bg_held(fd):
                    _bg_mark(args[0], args[1:])
                    return
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        except OSError:
            pass
    try:
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__)] + list(args), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError:
        pass


def _today(fn, *args):


    try:
        import today
        getattr(today, fn)(*args)
    except Exception:  # noqa: BLE001
        pass


def page_answer(recording, reps, exercise='', counted=None):


    lab = write_label(recording, reps, exercise or '', 'on the Today page', counted=counted, pending_sheet=True)
    log('%s: answer on the Today page %s%s' % (recording, runs_text(lab),
                                                ', replaced ' + lab['replaced'] if lab.get('replaced') else ''))
    spawn('page-answer', recording)
    return lab


def page_answer_sync(recording):
    """The background half of page_answer: "Actual reps" written on the set's row (when the row is in the sheet; a set
    still in the queue is written with it), then the exercise learned again and the set counted again (learn_from),
    which also remakes its replay."""
    lab = load_labels().get(recording)
    if not lab or lab.get('source') != 'on the Today page':
        return '%s: no answer from the page to write' % recording
    w = writer()
    line = '%s: %s' % (recording, runs_text(lab))
    if w:
        try:
            with Locked():
                if (sum(r.get('Recording') == recording for r in read_table('Sets')) == 1
                        and _send_answer(w, recording, lab)):
                    line += ', "Actual reps" written'
        except SheetError as e:
            line += '; "Actual reps" not written yet (%s)' % e
    if os.environ.get('SHEET_NO_LEARN'):
        spawn_replay()
        return line
    return line + '\n' + learn_from(recording)


def take_answer(path):


    try:
        with open(path, 'rb') as f:
            data = f.read()
        h, res, lb = liftfiles.read(data)
        a = liftfiles.answer(data, h)
    except (OSError, ValueError):
        return None
    if not a or a['reps'] is None:
        return None
    rec = os.path.splitext(os.path.basename(path))[0]
    if liftfiles.is_test(h) and not tests_allowed(writer()):
        return None
    if is_deleted(rec):
        log('%s: the stick\'s answer not taken: the set is deleted' % rec)
        return None
    labels = load_labels()
    old = labels.get(rec)
    at = float(a['at'] or 0) or time.time()
    if old:
        if old.get('source') == 'on the stick' and old.get('answered_at') == a['at'] and (
                old.get('reps') == a['reps'] or (old.get('runs') or [])[:1] == [a['reps']]
                or (a['how'] == 'yes' and sum(old.get('runs') or []) == a['reps'])):
            return None                                   # this answer is known already (a side, or both sides)
        if old.get('source') != 'on the stick' and label_epoch(old) > at:
            log('%s: the stick\'s answer %d (%s) is older than %s from %s: kept that' % (
                rec, a['reps'], time.strftime('%H:%M', time.localtime(at)), runs_text(old), old.get('source')))
            return None
    ex = (lb or {}).get('exercise', '') or (old or {}).get('exercise', '')
    said = a['reps']
    if a['how'] == 'yes' and not (lb or {}).get('reps') and one_sided(ex):

        # recording, both sides, so it must not be read as a count a side. Even: half a side. Odd: not a label.
        if said % 2:
            log('%s: the stick\'s own count %d was confirmed for an exercise done one side at a time: an odd count of '
                'both sides is not taken (say the count a side)' % (rec, said))
            return None
        said = '%d+%d' % (said // 2, said // 2)
    lab = write_label(rec, said, ex, 'on the stick', at=at, answered_at=a['at'], how=a['how'], asked=a['asked'], pending_sheet=True,
                      counted=a['shown'] if a['shown'] or (res and not res['reps']) else (res or {}).get('reps'))
    if lab is None:
        return None
    w = writer()
    line = '%s: answer on the stick %s (%s)%s' % (rec, runs_text(lab), a['how'] or '-',
                                                  ', replaced ' + lab['replaced'] if lab.get('replaced') else '')
    if w:
        try:
            with Locked():
                if sum(r.get('Recording') == rec for r in read_table('Sets')) == 1:
                    _send_answer(w, rec, lab)
        except SheetError as e:
            line += '; "Actual reps" not written yet (%s)' % e
    log(line)
    if not os.environ.get('SHEET_NO_LEARN'):
        spawn('learn-from', rec)
    return line


def drop_label(recording):
    """A wrong answer taken back: the label goes, "Actual reps" is cleared on its row, and the exercise is learned
    again from the labels left (its profile is forgotten when none is left). Returns a short line."""
    with _locked_labels() as labels:
        lab = labels.pop(recording, None)
        if not lab:
            return '%s: no answer known for it' % recording
        _save_labels(labels)
    w = writer()
    if w:
        try:
            with Locked():
                if recording not in load_labels():
                    w.update('Sets', {'Recording': recording}, {'Actual reps': ''})
        except SheetError:
            pass
    ex = lab.get('exercise') or ''
    left = [r for r, l in labels.items() if ex_key(l.get('exercise')) == ex_key(ex)]
    if ex and not left:
        ok, out = learn_cmd('forget', ex)
        line = 'no answer left for "%s": %s' % (ex, out.splitlines()[-1] if out else 'profile forgotten')
    elif ex:
        ok, out = learn_cmd('learn', ex)
        line = 'learned "%s" again from %d answers: %s' % (ex, len(left), out.splitlines()[-1] if out else '?')
    else:
        line = 'no exercise name'
    if w:
        try:
            with Locked():
                reread_one(recording, ex or None, 'answer dropped')
                write_exercises()
        except SheetError:
            pass
    log('%s: answer %s dropped; %s' % (recording, runs_text(lab), line))
    return '%s: answer %s dropped; %s' % (recording, runs_text(lab), line)


def actual_reps_waiting(sets_rows):
    """Sets rows whose "Actual reps" (typed by a person) is not yet a label here: [(recording, reps text, exercise)]."""
    labels = load_labels()
    out = []
    for r in sets_rows:
        t = str(r.get('Actual reps', '')).strip()
        rec = r.get('Recording')
        if not t or not rec:
            continue
        n, runs = parse_reps(t)
        if n is None:
            continue
        if len(runs) == 1 and one_sided(r.get('Exercise') or (labels.get(rec) or {}).get('exercise')):
            n, runs = 2 * n, [n, n]
        lab = labels.get(rec)
        if not lab or lab.get('reps') != n or (len(runs) > 1 and lab.get('runs') != runs) or \
                (r.get('Exercise') and ex_key(lab.get('exercise')) != ex_key(r.get('Exercise'))):
            out.append((rec, t, r.get('Exercise') or ''))
    return out


def learn_sync():


    w = writer()
    if not w:
        return 'no sheet address yet'
    before = load_labels()
    rows = live(read_table('Sets'))
    todo = actual_reps_waiting(rows)
    # A queued set can reach the sheet without a separate answer update,
    # and an update can succeed even if its reply is lost.
    pending = {rec for rec, lab in before.items() if lab.get('pending_sheet')}
    if pending:
        matched = set()
        seen = set()
        for row in rows:
            rec = row.get('Recording')
            if rec not in pending:
                continue
            lab = before[rec]
            if rec in seen:
                matched.discard(rec)
            elif (str(row.get('Actual reps', '')).strip() == str(runs_text(lab))
                  and ex_key(row.get('Exercise')) == ex_key(lab.get('exercise'))):
                matched.add(rec)
            seen.add(rec)
        if matched:
            with _locked_labels() as labels:
                for rec in matched:
                    if labels.get(rec) == before[rec]:
                        del labels[rec]['pending_sheet']
                _save_labels(labels)
    lines = []
    for rec, _, _ in todo:
        # A direct edit is saved locally before its worker updates the sheet.
        # Until acknowledgement, a conflicting sheet value may be the old copy.
        if (before.get(rec) or {}).get('pending_sheet'):
            continue
        try:
            # The initial scan only identifies work. Fetch the current answer
            # again, and never overwrite a concurrent correction with that scan.
            rows = [r for r in live(read_table('Sets')) if r.get('Recording') == rec]
            if len(rows) != 1:
                continue
            current = actual_reps_waiting(rows)
            if not current:
                continue
            _, t, ex = current[0]
            counted = maths_count(rows[0])
            with _locked_labels() as labels:
                if labels.get(rec) != before.get(rec):
                    continue
                _write_label(labels, rec, t, ex, 'typed in the sheet', counted=counted)
        except ValueError:
            continue
        lines.append(learn_from(rec))
    return '\n'.join(lines) if lines else 'nothing new in "Actual reps"'


# Every set in the sheet gets a replay page (lift/replay/: the bar's path, tilt and speed, played back), made in the
# background after its row is written, re-read or corrected, by `sheet.py replay` (one job at a time; a second start
# while one runs asks it to go round once more). The page is counted the way the row was, so it says what the sheet
# says. Pages are private to the account.
REPLAYS = os.environ.get('LIFT_REPLAYS', os.path.join(ESP32, 'lift', 'replays'))
REPLAY_CONF = os.environ.get('REPLAY_CONF', os.path.join(HERE, 'replay.conf'))
REPLAY_PAGE = os.path.join(ESP32, 'lift', 'replay', 'page.py')
REC_RE = re.compile(r'^[0-9]{1,5}(-[0-9]{8}-[0-9]{4})?(-[a-z0-9]{1,8})?$')   # NNN[-date-time][-b] (liftfiles.name_for)


def replay_base():
    b = os.environ.get('REPLAY_BASE')
    b = (b or '').rstrip('/')
    return b if re.match(r'^https?://[A-Za-z0-9.\-]+(:[0-9]{1,5})?$', b) else ''


def replay_link(rec):
    b = replay_base()
    return '%s/replay/%s.html' % (b, rec) if b and REC_RE.match(rec or '') else ''


def replay_info(rec):
    """What the replay job wrote beside a page (<rec>.json), or None when the set has no page."""
    if not REC_RE.match(rec or '') or not os.path.isfile(os.path.join(REPLAYS, rec + '.html')):
        return None
    return _replay_summary(rec)


def _replay_summary(rec):
    try:
        with open(os.path.join(REPLAYS, rec + '.json')) as f:
            info = json.load(f)
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError):
        return {}


def saved_replay(rec):
    """An older set's evidence may survive in the summary even if its HTML needs rebuilding."""
    info = replay_info(rec)
    if info is None and REC_RE.fullmatch(rec) and os.path.isfile(os.path.join(REPLAYS, rec + '.json')):
        return _replay_summary(rec)
    return info


def ours(cell, rec):
    """A Replay cell that holds one of our links for this set (any host): the job may rewrite it; anything else was
    typed by someone and is left alone."""
    return bool(re.match(r'^https?://[^\s/]+/replay/%s\.html$' % re.escape(rec), str(cell or '').strip()))


def replay_labels(row):
    """The labels a page shows, from a Sets row (what the sheet says)."""
    g = row.get
    out = {'exercise': g('Exercise', ''), 'weight': g('Weight (lb)', ''), 'date': g('Date', ''), 'time': g('Time', ''),
            'reps': g('Reps', ''), 'partials': g('Partial reps', ''), 'best': g('Best speed (m/s)', ''),
            'last': g('Last speed (m/s)', ''), 'slowed': g('Slowed (%)', ''), 'counted_by': g('Counted by', ''),
            'actual': g('Actual reps', ''), 'note': g('Note', ''), 'limit': g('Limit (%)', ''),
            'past': g('Past limit at rep', '')}
    sides = row_sides(row)
    if sides:
        out['sides'] = sides
    out.update(set_setup(row))
    return out


def replay_for_row(info, row):
    """A correction may have changed the exercise since this recording's page was made."""
    rec = str(row.get('Recording') or '')
    if not REC_RE.fullmatch(rec) or not isinstance(info, dict) or info.get('recording', rec) != rec:
        return {}
    labels = info.get('labels')
    if isinstance(labels, dict) and 'exercise' in labels:
        if ex_key(str(labels['exercise'] or '')) != ex_key(str(row.get('Exercise') or '')):
            return {}
    return info


_UNREAD = object()


def set_setup(row, arrival=None, replay=_UNREAD, start_epoch=None):
    """Only replay setup labels. An empty arrival dict is supplied solely for a new queue item, to carry the
    very same settings through to record_set. Recounts and page builds never capture today's phase settings."""
    rec = str(row.get('Recording') or '')
    if not REC_RE.fullmatch(rec):
        return {}
    try:
        import today
        kept = today.saved_setup(row)
        labels = {}
        if kept is None or 'setup' not in kept:
            info = saved_replay(rec) if replay is _UNREAD else replay
            if info is not None:
                labels = replay_for_row(info, row).get('labels')
                if not isinstance(labels, dict):
                    labels = {}
            elif kept is None and arrival is not None:
                arrival.update(today.capture_setup(row.get('Exercise') or '', start_epoch))
                kept = arrival
            elif kept is None:
                # Only a place set strictly before this day can describe an unsnapshotted set.
                day = datetime.date.fromisoformat(str(row.get('Date') or ''))
                p = today.placement(row.get('Exercise') or '') or {}
                if p.get('at') and datetime.date.fromtimestamp(p['at']) < day:
                    kept = {'placement': {'on': p['on'], 'usb': p.get('usb')}}
        # Older placements sometimes included explicit phase facts. Fill only their gaps from the
        # original replay. A new snapshot's null starts/placement explicitly means it wasn't stated.
        kept = kept or {}
        p = kept.get('placement') or {}
        setup = kept.get('setup') or {}
        if setup.get('uncertain') or (not p and labels.get('uncertain')):
            return {'uncertain': True}
        on = p.get('on', labels.get('stick_on'))
        usb = p.get('usb') if p.get('on') == 'bar' else None
        if usb is None and labels.get('stick_on') == 'bar':
            usb = labels.get('usb')
        direction = setup.get('concentric', p.get('concentric', labels.get('concentric')))
        starts = setup.get('starts', p.get('starts', labels.get('starts')))
        out = {}
        if on in today.ON_VALUES:
            out['stick_on'] = on
        machine = p.get('machine') if p else labels.get('machine')
        if today.on_machine(on) and isinstance(machine, str) and machine:
            out['machine'] = machine
        if on == 'bar' and usb in ('left', 'right'):
            out['usb'] = usb
        if direction == 'down' and (on is None or on in today.DOWN_MOUNTS):
            out['concentric'] = 'down'
        if starts in today.STARTS:
            out['starts'] = starts
        return out
    except Exception:  # noqa: BLE001 (never in a set's way)
        return {}


def replay_place(row):
    """Compatibility for callers interested only in placement."""
    return {k: v for k, v in set_setup(row).items() if k in ('stick_on', 'usb')}


# a moving part of a machine) is measured as every other: its "reps" are the stick's upward moves. Turning the whole
# measurement over needs the counting (lift/analyze.py) and the learner, which are not this program's: until then its
# sets say plainly which way the stick moved for each group of columns.
DOWN_NOTE = ('concentric is down for this exercise and not measured that way yet. Set speeds, Mean speed, Peak speed '
             'and Concentric times describe the stick moving up (the eccentric here). Eccentric times and speeds '
             'describe the stick moving down (the concentric here).')


def _page_version():
    try:
        return int(re.search(r'^VERSION = (\d+)', open(REPLAY_PAGE).read(), re.M).group(1))
    except (OSError, AttributeError, ValueError):
        return 0


def recording_path(rec):
    for p in (os.path.join(LIFT, rec + '.bin'), os.path.join(LIFT, 'fixtures', rec + '.bin'),
              os.path.join(os.environ.get('LIFT_DIR', LIFT), rec + '.bin')):
        if os.path.isfile(p):
            return p
    return None


def make_replay(rec, row):
    """One page for a set (the lift folder's Python, lift/replay). Returns (ok, short line)."""
    path = recording_path(rec)
    if not path:
        return False, 'its recording is not on the service'
    labs = replay_labels(row)
    mc = stored_maths_count(rec)
    if mc is not None:
        labs['_maths'] = mc
    args = [LIFT_PY, '-m', 'replay', 'make', path, '--out', REPLAYS, '--labels', json.dumps(labs)]
    if not os.environ.get('SHEET_NO_CAL'):
        args.append('--try-cal')
    # the row's exercise counts it only where the row says a learned layer looked at it ("Counted by" not blank: a

    if str(row.get('Exercise', '')).strip() and str(row.get('Counted by', '')).strip():
        args += ['--exercise', str(row['Exercise']).strip()]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=300, cwd=os.path.join(ESP32, 'lift'))
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        return False, 'the replay maker failed (%s)' % type(e).__name__
    if not out.get('ok'):
        return False, 'no page: %s' % out.get('why', '?')
    return True, 'page %d KB in %.1f s%s' % (out['bytes'] // 1024, out['seconds_to_make'],
                                            '' if out.get('matched') else ' (its count differs from the row: said on it)')


def replay_job(only=None, force=False, dry=False):
    """Makes the pages that are missing or out of date (a row changed, or the page's code), and writes each set's link
    into its "Replay" cell when the cell is blank or holds an older link of ours. only: one recording (made whatever its
    state). Returns lines. One job at a time: a second one started meanwhile leaves a note and the first goes round
    again."""
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    lockf = open(_state('replay.lock'), 'w')
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        _save('replay-again', {'at': time.time()})
        return ['another replay job is running: it will go round once more']
    lines = []
    try:
        for _ in range(5):
            try:
                os.remove(_state('replay-again'))
            except OSError:
                pass
            lines += _replay_round(only, force, dry)
            if dry or only or not os.path.exists(_state('replay-again')):
                break
            force = False
    finally:
        fcntl.flock(lockf, fcntl.LOCK_UN)
        lockf.close()
    return lines


def _replay_round(only, force, dry=False):


    w = writer()
    if not w:
        return ['no sheet address yet']
    try:
        rows = read_table('Sets')
    except SheetError as e:
        log('replays: Sets not read (%s)' % e)
        return ['Sets not read: %s' % e]
    lines = []
    link_base = replay_base()
    version = _page_version()
    reps_cache = []
    for row in live(rows):
        rec = str(row.get('Recording', '')).strip()
        if not REC_RE.match(rec) or (only and rec != only):
            continue
        info = replay_info(rec)
        changed = force or only or not info or info.get('labels') != replay_labels(row)
        # Version 18 adds optional measurements. Leave a matching v17 page and its
        # existing cells together until an edit or an explicit rebuild. Still repair links.
        retained = not changed and version == 18 and info.get('page_version') == 17
        if changed or (not retained and info.get('page_version') != version):
            t0 = time.time()
            ok, what = make_replay(rec, row)
            log('%s replay: %s' % (rec, what) if ok else '%s replay NOT made: %s' % (rec, what))
            lines.append('%s: %s' % (rec, what))
            if not ok:
                continue
            info = replay_info(rec)
        if not retained and info:
            lines += fill_rep_cells(w, rec, info, reps_cache, dry)
        if dry:
            continue
        link = replay_link(rec)
        cell = str(row.get('Replay', '')).strip()
        if not link or cell == link or (cell and not ours(cell, rec)):
            continue
        try:
            with Locked():
                if is_deleted(rec):
                    continue
                try:
                    w.update('Sets', {'Recording': rec}, {'Replay': link})
                except SheetError as e:
                    if 'no such column' not in str(e):
                        raise
                    w.ensure({'Sets': TABLES['Sets']})     # (the door adds a missing column by itself)
                    w.update('Sets', {'Recording': rec}, {'Replay': link})
            lines.append('%s: link written' % rec)
        except SheetError as e:
            log('%s replay link not written: %s' % (rec, e))
            lines.append('%s: link not written (%s)' % (rec, e))
    if dry:
        n = sum(1 for x in lines if ' would get ' in x)
        lines.append('(dry run: nothing written; %d set%s would have rep cells changed)' % (n, '' if n == 1 else 's'))
        return lines
    if not link_base:
        lines.append('no REPLAY_BASE setting: pages made, no links written')
    return lines or ['every set has an up-to-date replay']


def _cell_same(a, b):
    a, b = str(a if a is not None else '').strip(), str(b if b is not None else '').strip()
    if a == b:
        return True
    try:
        return abs(float(a) - float(b)) < 1e-6
    except ValueError:
        return False


def fill_rep_cells(w, rec, info, cache, dry=False):


    if not cache:
        try:
            cache.append(read_table('Reps'))
        except SheetError as e:
            cache.append([])
            log('replays: Reps not read (%s)' % e)
    mine = [r for r in cache[0] if str(r.get('Recording', '')).strip() == rec]
    if not mine:
        return []
    cells = (info or {}).get('rep_cells') or {}
    old_new = {o: n for n, o in RENAMED['Reps'].items()}      # a page made before the rename keeps the old names
    cells = {no: {old_new.get(h, h): v for h, v in (c or {}).items()} for no, c in cells.items()}
    send = []
    for r in mine:
        no = str(r.get('Rep', '')).strip()
        if not no:
            continue
        want = {h: '' for h in REP_EXTRA}
        if not str(r.get('Note', '')).startswith('not a rep'):
            want.update({h: v for h, v in (cells.get(no) or {}).items() if h in want})
        if all(_cell_same(r.get(h, ''), want[h]) for h in REP_EXTRA) and all(h in r for h in REP_EXTRA):
            continue
        send.append(dict({'Recording': rec, 'Rep': r['Rep']}, **want))
    if not send:
        return []
    if dry:
        out = []
        for x in send:
            r = next(r for r in mine if str(r.get('Rep', '')).strip() == str(x['Rep']).strip())
            ch = ['%s "%s" -> "%s"' % (h, r.get(h, '(no column)') if h in r else '(no column)', x[h]) for h in REP_EXTRA
                  if not (h in r and _cell_same(r.get(h, ''), x[h]))]
            out.append('%s rep %s would get: %s' % (rec, x['Rep'], '; '.join(ch)))
        return out
    try:
        with Locked():
            if is_deleted(rec):              # deleted while this round ran: its rows are not written back
                return []
            w.set_cells('Reps', send)
        for x in send:                         # the copy read this round now holds what was written
            for r in mine:
                if str(r.get('Rep', '')).strip() == str(x['Rep']).strip():
                    r.update({h: x[h] for h in REP_EXTRA})
        return ['%s: %d rep row%s given the replay\'s numbers' % (rec, len(send), '' if len(send) == 1 else 's')]
    except SheetError as e:
        log('%s rep numbers not written: %s' % (rec, e))
        return ['%s: rep numbers not written (%s)' % (rec, e)]


def spawn_replay():
    """The replay job in the background (never waits, never fails the caller)."""
    if not os.environ.get('SHEET_NO_REPLAY'):
        spawn('replay', 'all')


def replay_count():
    try:
        return sum(1 for f in os.listdir(REPLAYS) if f.endswith('.html') and REC_RE.match(f[:-5]))
    except OSError:
        return 0


def rows_for(path, name=None, exercise=None, weight=None, cal=False, a=None, c=None, arrival=None, setup_row=None):


    with open(path, 'rb') as f:
        h, res, lb = liftfiles.read(f.read())
    name = name or os.path.splitext(os.path.basename(path))[0]
    ex = exercise if exercise is not None else (lb['exercise'] if lb else '')
    lab = load_labels().get(name)
    n_take, src, runs = taken_runs(lab, lb, one_sided(ex))
    if a is None:
        a, c = analyse_set(path, n_take, cal, ex or None)
    when = datetime.datetime.fromtimestamp(h['start_epoch']) if h['start_epoch'] else None
    date = when.strftime('%Y-%m-%d') if when else ''
    clock = when.strftime('%H:%M') if when else ''
    wt = weight if weight is not None else (lb['weight'] if lb and lb['weight'] is not None else '')
    if isinstance(wt, float) and wt.is_integer():
        wt = int(wt)
    rate = h['measured_hz'] or h['nominal_hz']
    limit = res['limit'] if res else (lb['limit'] if lb else None)
    notes = []
    if lb:
        notes.append('set %d of %d' % (lb['set_no'], lb['sets']) if lb['sets'] else 'set %d' % lb['set_no'])
    reps = []
    maths_n = a['reps'] if a is not None else None
    _MATHS_SEEN[name] = maths_n
    n = n_take
    n_rows = n if n is not None else maths_n      # the reps the rows are worked out over
    if a is None:
        notes.append('the service could not work it out' + ('; the stick\'s numbers' if res and res['worked_out'] else ''))
        srow = dict(Reps=n if n is not None else '', **{
            'Partial reps': res['partials'] if res and res['worked_out'] else '',
            'Best speed (m/s)': _num(res['best'], 2) if res and res['worked_out'] and res['reps'] else '',
            'Last speed (m/s)': _num(res['last'], 2) if res and res['worked_out'] and res['reps'] else '',
            'Slowed (%)': round(res['slowed']) if res and res['worked_out'] and res['reps'] else '',
            'Past limit at rep': (res['limit_rep'] or '') if res else ''})
    else:
        use = bool(closed_rows() and n_rows and isinstance(c, dict) and not c.get('why') and
                   len(c.get('lifts') or []) == n_rows and
                   all(x.get('mean') is not None and x.get('net') is not None for x in c['lifts']))
        if use:
            # (lift-closed-fixes 7) the closed calculation measures full reps only: whether any rep was partial is not
            # known, so the cell is blank (not 0)
            lifts, best, last, loss, partials = c['lifts'], c.get('best'), c.get('last'), c.get('loss'), ''
        else:
            lifts, best, last, loss, partials = a['lifts'], a.get('best'), a.get('last'), a.get('loss'), a['partials']
        timed = [x for x in lifts if not x['partial'] and x['mean'] is not None]

        # are the sides by the runs' sizes (time order), and every speed cell keeps the sides apart
        sc = SIDES.cells(lifts, runs) if use and runs else None
        side_of, side_best = {}, {}
        if sc:
            best, last, loss = sc['best'], sc['last'], sc['loss']
            side_of = sc['side_of']
            side_best = {i + 1: s['best'] for i, s in enumerate(sc['sides'])}
            past = None
            if limit:
                for s in sc['sides']:            # each rep against its own side's best; the first in time order
                    st = [x for x in s['lifts'] if not x['partial'] and x['mean'] is not None]
                    kk = limit_rep(st, limit)
                    if kk is not None:
                        past = st[kk]['no']
                        break
        else:
            k = limit_rep(timed, limit or 0)
            past = timed[k]['no'] if k is not None else None
        srow = {'Reps': n if n is not None else '', 'Partial reps': partials,
                'Best speed (m/s)': _num(best, 2) if timed and best is not None else '',
                'Last speed (m/s)': _num(last, 2) if timed and last is not None else '',
                'Slowed (%)': round(100 * loss) if timed and loss is not None else '',
                'Past limit at rep': (past or '') if limit else ''}
        trust = a['trust']
        if a['fell'] or 'moved or fell' in trust:
            notes.append('Stick moved or fell')
        else:
            short = {'speeds doubtful': 'speeds doubtful', 'the stick turned on the bar': 'stick turned on bar'}.get(trust)


            # doubtful", the maths' doubt about its own count, is no longer written: the maths does not count.
            if short and (short == 'stick turned on bar' or not use):
                notes.append(short)
        if n is None and not a['reps'] and not a['fell']:
            notes.append('no reps found')
        if n is None and a['reps'] and not a['fell']:
            notes.append(NO_COUNT_NOTE)
        dw = doubt_words_of(sc['best_lift'], sc['side_best_lift'], sc['last_lift']) if sc else doubt_words(timed, best)
        if dw:
            notes.append(dw)
        if sc:
            notes.append('; '.join('side %d: best %s, last %s, slowed %s' % (
                i + 1, '%.2f' % s['best'] if s['best'] is not None else '-',
                '%.2f' % s['last'] if s['last'] is not None else '-',
                '%d%%' % round(100 * s['loss']) if s['loss'] is not None else '-') for i, s in enumerate(sc['sides'])))
            if not SIDES.breaks_agree(lifts, runs):
                notes.append('the longest pause between reps is not where the sides change, so the sides may be mixed')

        if closed_rows() and n and not use and not a['fell']:
            notes.append('the movement does not show %d reps clearly, so this set\'s rep rows and speeds are doubtful%s' % (
                n, '' if src == 'said' else ': ' + UNCLEAR))
        prev_end = None
        for x in lifts:
            nt = []
            if x['partial']:
                nt.append('partial')
            if not x['speed_sure'] or (x['net'] is not None and x['net'] < 0):
                nt.append('speed doubtful')
            sd = side_of.get(x['no'], '')
            rb = side_best.get(sd) if sd else best
            reps.append({'Date': date, 'Time': clock, 'Exercise': ex, 'Weight (lb)': wt, 'Rep': x['no'],
                         CONC_TIME: _num(x['secs'], 2), 'Mean speed (m/s)': _num(x['mean'], 2),
                         'Peak speed (m/s)': _num(x['peak'], 2),
                         # (lift-closed-fixes 8) a range below nothing is not a range: blank (the rep's speed doubtful)
                         'Range (in)': _num(x['net'] / IN, 1) if x['net'] is not None and x['net'] >= 0 else '',
                         SINCE_LAST: '' if prev_end is None else _num((x['start'] - prev_end) / rate, 2),
                         "Slower than set's best (%)": round(100 * max(0.0, 1 - x['mean'] / rb))
                         if rb and x['mean'] is not None else '',
                         'Note': ', '.join(nt), 'Recording': name, 'Side': sd,
                         LIFT_AT: _num(x['start'] / rate, 2) if x.get('start') is not None and rate else ''})
            prev_end = x['end']
    # A reread can use another exercise's profile, but the corrected sheet exercise wins on the written row.
    prior = setup_row or {}
    identity = dict(Recording=name, Date=prior.get('Date') or date, Exercise=prior.get('Exercise') or ex)
    if set_setup(identity, arrival, start_epoch=h['start_epoch']).get('concentric') == 'down':
        notes.append(DOWN_NOTE)
    if arrival is not None and lb and lb.get('from_plan'):
        arrival['plan_label'] = lb
        arrival['movement_start'] = h['start_epoch']
    if h['stop_reason'] == 1:
        notes.append('stopped by itself at 3 minutes')
    elif h['stop_reason'] == 2:
        notes.append('stopped: the stick ran out of room')
    if h['lost']:
        notes.append('%d readings lost' % h['lost'])
    if lab and lab.get('replaced'):
        notes.append('answer %s replaced %s' % (runs_text(lab), lab['replaced']))
    srow.update({'Date': date, 'Time': clock, 'Exercise': ex, 'Weight (lb)': wt,
                 'Limit (%)': '' if limit is None else (limit if limit else 'Off'),
                 'Planned reps': (lb['reps'] or '') if lb else '', 'Seconds': _num(h['seconds'], 1),
                 'Note': '; '.join(notes), 'Recording': name,
                 'Actual reps': runs_text(lab) if lab else '', 'Counted by': count_words(src, n, lab, runs)})
    return {k: srow.get(k, '') for k in TABLES['Sets']['headers'] if k != 'Replay'}, reps


# ------------------------------------------------------------------ the queue
def ingest(path, exercise=None, weight=None, cal=False, by_hand=False):
    """A recording arrived (or is pushed by hand): into the queue unless it is a test or was sent already, then the
    queue is sent. Returns a short line for the caller."""
    path = os.path.abspath(path)
    try:
        with open(path, 'rb') as f:
            data = f.read()
        h, _, _ = liftfiles.read(data)
    except (OSError, ValueError) as e:
        return 'not a Lift recording (%s)' % e
    name = os.path.splitext(os.path.basename(path))[0]
    item = uploads.receipt(name) if os.path.dirname(path) == os.path.abspath(LIFT) else None
    if item and liftfiles.sha(data) != item['sha']:
        raise SheetError('recording changed during upload')
    out = _ingest_locked(path, name, h, exercise, weight, cal, by_hand)
    ans = take_answer(path)
    if ans:
        out += '\n' + ans
    if item:
        w = writer()
        done = is_deleted(name) or bool(w and name in _load('sent.json', {}).get(w.ident, {}))
        uploads.finish(name, item, done)
    return out


def retry_uploads():
    if not uploads.due():
        return
    with open(_state('retry-uploads.lock'), 'a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        for name in uploads.due():
            item = uploads.receipt(name)
            if not item:
                continue
            try:
                path = os.path.join(LIFT, name + '.bin')
                if not os.path.isfile(path) or os.path.islink(path):
                    raise OSError('missing upload')
                ingest(path)
            except (SheetError, ValueError, OSError) as e:
                uploads.finish(name, item, False)
                log('%s: upload retry pending (%s)' % (name, type(e).__name__))


def _ingest_locked(path, name, h, exercise, weight, cal, by_hand):
    with Locked():
        w = writer()
        if liftfiles.is_test(h) and not tests_allowed(w):
            log('%s left out: a test recording' % name)
            return '%s left out: a test recording (they never go to the sheet)' % name
        if is_deleted(name):
            log('%s left out: deleted' % name)
            return ('%s is deleted: left out (it was deleted %s; `sheet.py restore %s` puts it back)'
                    % (name, deleted_sets()[name].get('by', ''), name))
        sent = _load('sent.json', {})
        dest = w.ident if w else ''
        if not by_hand and dest and name in sent.get(dest, {}):
            return '%s is in the sheet already' % name
        q = _load('queue.json', [])
        item = next((x for x in q if x['name'] == name), None)
        if item is None:
            item = dict(name=name, path=path, added=time.time(), tries=0)
            q.append(item)
        item['path'] = path
        if exercise is not None:
            item['exercise'] = exercise
        if weight is not None:
            item['weight'] = weight
        if cal:
            item['cal'] = True
        _save('queue.json', q)
        log('%s queued%s' % (name, ' (by hand)' if by_hand else ''))
        out = flush_locked()
    if 'Sets row' in out and not os.environ.get('SHEET_NO_SYNC'):
        spawn('learn-sync')
    if 'Sets row' in out:
        spawn_replay()
        spawn_exercises_sync()
    return out


def flush():
    with Locked():
        return flush_locked()


def flush_locked():
    q = _load('queue.json', [])
    gone = deleted_sets()
    if not q and not any(v.get('sheet') != 'removed' for v in gone.values()):
        return 'nothing waiting'
    w = writer()
    if not w:
        if not q:
            return 'nothing waiting'
        note_status(last_try=time.time(), last_error='no sheet address yet')
        return '%d waiting: no sheet address yet' % len(q)
    sent = _load('sent.json', {})
    mine = sent.setdefault(w.ident, {})
    done, lines = 0, []
    st = _load('status.json', {})
    if any(v.get('sheet') != 'removed' for v in gone.values()):
        try:
            lines += [x for x in _sync_deleted_locked(w).splitlines() if ' out of the sheet' in x]
        except (SheetError, NotImplementedError) as e:
            log('deleted sets not taken out of the sheet yet: %s' % e)
    while q:
        it = q[0]
        if it['name'] in gone:
            log('%s left out of the queue: deleted' % it['name'])
            lines.append('%s: deleted, left out' % it['name'])
            q.pop(0)
            _save('queue.json', q)
            continue
        if not os.path.exists(it.get('path') or '') and not it.get('rows'):
            log('%s dropped from the queue: its file is gone' % it['name'])
            lines.append('%s: file gone, dropped' % it['name'])
            q.pop(0)
            _save('queue.json', q)
            continue
        try:
            try:
                with open(it['path'], 'rb') as f:
                    h = liftfiles.read(f.read())[0]
            except (OSError, ValueError, KeyError):
                if not it.get('rows'):
                    raise
                h = None                    # a set put back from the rows kept at its delete
            if h is not None and liftfiles.is_test(h) and not tests_allowed(w):
                lines.append('%s: a test recording, dropped' % it['name'])
                q.pop(0)
                _save('queue.json', q)
                continue
            if st.get('ensured') != w.ident:
                w.ensure(TABLES)
                st['ensured'] = w.ident
                note_status(ensured=w.ident)
            gv = '%s:%s' % (w.ident, guide_rows()[1])
            if st.get('guide') != gv:
                try:
                    sync_guide(w)
                except SheetError as e:      # never in the way of a set: tried again at the next one
                    log('Guide tab not written: %s' % e)
                st['guide'] = gv
            t0 = time.time()
            arrival = None if it.get('restored') or it['name'] in mine else {}
            srow, rrows = _item_rows(it, arrival)
            _today('record_set', srow, rrows, arrival or {})
            r = w.write_set(srow, rrows)
            keep_maths_count(it['name'])
        except SheetError as e:
            it['tries'] = it.get('tries', 0) + 1
            it['last_error'] = str(e)
            _save('queue.json', q)
            note_status(last_try=time.time(), last_error=str(e))
            log('%s not written: %s (%d waiting)' % (it['name'], e, len(q)))
            lines.append('%s not written: %s; %d waiting' % (it['name'], e, len(q)))
            break
        except (OSError, ValueError) as e:
            log('%s dropped: %s' % (it['name'], e))
            lines.append('%s dropped: %s' % (it['name'], e))
            q.pop(0)
            _save('queue.json', q)
            continue
        mine[it['name']] = dict(at=time.time(), sets=r['sets'], reps=len(rrows))
        _save('sent.json', sent)
        q.pop(0)
        _save('queue.json', q)
        done += 1
        msg = '%s: Sets row %s, %d Reps rows (%d new) in %.1f s%s' % (
            it['name'], r['sets'], len(rrows), r['reps_added'], time.time() - t0,
            (' [%s %s lb]' % (srow['Exercise'], srow['Weight (lb)'])) if srow['Exercise'] else '')
        log(msg + (' (test door)' if w.test else ''))
        lines.append(msg)
        note_status(last_write=time.time(), last_written=it['name'], last_error='', writer=w.name)
    return '\n'.join(lines) if lines else 'nothing waiting'


# ------------------------------------------------------------------ the plan
# Signs people type in an exercise name that the stick's letters do not have, and what is shown instead.

_PLAIN = {'\u00b0': ' deg', '\u00d7': 'x', '\u2044': '/', '\u2013': '-', '\u2014': '-', '\u2212': '-',
          '\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u2026': '...', '\u00a0': ' '}


def _ascii(s):
    """A name as the stick can show it: accents taken off, a few signs written out, anything else it has no letter
    for dropped (never a reason to leave a whole plan row out)."""
    s = ''.join(_PLAIN.get(c, c) for c in s)
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(_PLAIN.get(c, c) for c in s if not unicodedata.combining(c))
    s = ''.join(c for c in s if 32 <= ord(c) < 127 or c.isspace())
    return re.sub(r'\s+', ' ', s).strip()


def variation_text(value):
    """Optional single line of plain text, checked identically for a plan and a set correction."""
    if not isinstance(value, str) or not value.isprintable() or len(value) > guide.VARIATION_MAX:
        raise ValueError('variation must be plain text up to %d characters' % guide.VARIATION_MAX)
    value = value.strip()
    if value.startswith(('=', '+', '-', '@')):
        raise ValueError('variation cannot start with =, +, - or @')
    return value


def _cols(headers):
    """Column numbers by meaning, from the headers as shown (case and units ignored)."""
    low = [str(h).strip().lower() for h in headers]

    def col(*names, prefix=None):
        for i, h in enumerate(low):
            if h in names or (prefix and h.startswith(prefix)):
                return i
        return None

    return dict(ex=col('exercise', prefix='exercise'), w=col(prefix='weight'), s=col('sets'), r=col('reps'),
                l=col(prefix='limit'), date=col('date'), day=col('day'), note=col('note'), prog=col('progression'),
                variation=col('variation'))


def _cell(row, i):
    return str(row[i]).strip() if i is not None and i < len(row) else ''


def _blank(row):
    return not any(str(c).strip() for c in row)


def _check_row(row, ci):
    """(item, name, why) for one row: the item as the stick gets it, or None with the reasons (why)."""
    cell = lambda k: _cell(row, ci[k])  # noqa: E731
    name = _ascii(cell('ex'))
    why = []
    if not name:
        why.append('no exercise name')
    elif len(name) > NAME_MAX:
        why.append('name longer than %d letters' % NAME_MAX)
    elif not all(32 <= ord(c) < 127 for c in name):
        why.append('letters the stick cannot show')
    w = cell('w').lower().replace('lbs', '').replace('lb', '').strip()
    weight = None
    if w:
        try:
            weight = float(w)
            if not 0 <= weight <= 1000:
                why.append('weight %s is not 0 to 1000' % cell('w'))
        except (ValueError, OverflowError):
            why.append('weight "%s" is not a number' % cell('w'))
    sets = 1
    if cell('s'):
        try:
            sets = float(cell('s'))
            if sets != int(sets) or not 1 <= sets <= 20:
                raise ValueError
            sets = int(sets)
        except (ValueError, OverflowError):
            why.append('sets "%s" is not 1 to 20' % cell('s'))
    reps = None
    if cell('r'):
        try:
            reps = float(cell('r'))
            if reps != int(reps) or not 1 <= reps <= 50:
                raise ValueError
            reps = int(reps)
        except (ValueError, OverflowError):
            why.append('reps "%s" is not 1 to 50' % cell('r'))
    limit = None
    lv = cell('l').lower().replace('%', '').strip()
    if lv:
        if lv in ('off', 'none', 'no', '0'):
            limit = 0
        else:
            try:
                limit = float(lv)
                if limit != int(limit) or not 10 <= limit <= 40:
                    raise ValueError
                limit = int(limit)
            except (ValueError, OverflowError):
                why.append('limit "%s" is not Off or 10 to 40' % cell('l'))
    vi = ci.get('variation')
    try:
        variation = variation_text(row[vi]) if vi is not None and vi < len(row) else ''
    except ValueError as e:
        why.append(str(e))
    if why:
        return None, name, why
    if weight is not None and weight.is_integer():
        weight = int(weight)
    item = dict(exercise=name, weight=weight, sets=sets, reps=reps, limit=limit)
    if variation:
        item['variation'] = variation
    return item, name, []


def _check_numbered(headers, numbered):
    """(items, left_out) from (row number, row) pairs: good rows in order, bad ones named "row N (name): why"."""
    ci = _cols(headers)
    items, bad = [], []
    if ci['ex'] is None:
        return [], (['no "Exercise" column'] if numbered else [])
    for rn, row in numbered:
        if _blank(row):
            continue
        item, name, why = _check_row(row, ci)
        if why:
            bad.append('row %d%s: %s' % (rn, (' (%s)' % name[:20]) if name else '', '; '.join(why)))
            continue
        if len(items) >= MAX_PLAN:
            bad.append('row %d (%s): over the %d-row daily limit' % (rn, name[:20], MAX_PLAN))
            continue
        items.append(item)
    return items, bad


def check_plan(headers, rows):
    """(items, left_out) from plan rows as shown (the Plan tab, or one day's rows of it or of the Program). One row per
    exercise, in order. A bad row is left out and named. Checks: a name of 1 to 32 plain letters; weight 0 to 1000 (or
    blank); sets 1 to 20 (blank = 1); reps 1 to 50 (or blank: not given); limit Off or 10 to 40 (or blank: the stick's
    Limit row). Date and Day columns are not looked at here (todays_plan sorts rows by them first)."""
    return _check_numbered(headers, list(enumerate(rows, 2)))


WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
_DAY_SHORT = {'mo': 0, 'tu': 1, 'we': 2, 'th': 3, 'fr': 4, 'sa': 5, 'su': 6, 'weds': 2, 'thur': 3, 'thurs': 3,
              'tues': 1}


def weekday_of(label):
    """0 (Monday) to 6 (Sunday) for a weekday in any usual spelling ("Mon", "monday", "Thursday", "thu.", "Tues",
    "Mondays"), else None (a label such as "A", "Day 2", "Upper": such rows never apply by themselves)."""
    s = re.sub(r'[^a-z]', '', str(label or '').lower())
    if not s or re.search(r'\d', str(label or '')):
        return None
    for t in (s, s[:-1] if len(s) > 3 and s.endswith('s') else None):
        if not t:
            continue
        if t in _DAY_SHORT:
            return _DAY_SHORT[t]
        if len(t) >= 3:
            for i, d in enumerate(WEEKDAYS):
                if d.lower().startswith(t):
                    return i
    return None


_DATE_FORMATS = ('%Y-%m-%d', '%Y/%m/%d', '%m/%d/%Y', '%m/%d/%y', '%b %d, %Y', '%B %d, %Y', '%d %b %Y', '%d %B %Y',
                 '%a, %b %d, %Y', '%A, %B %d, %Y', '%a %b %d %Y', '%Y-%m-%d %H:%M:%S', '%m/%d/%Y %H:%M:%S',
                 '%Y-%m-%dT%H:%M:%S')


def parse_date(text, today=None):
    """A Plan row's Date as shown in the sheet (Google shows a date in the sheet's own format; US dates are month
    first) -> a date. '' -> None (undated). Raises ValueError when it is not a date."""
    s = re.sub(r'\s+', ' ', str(text or '')).strip()
    if not s:
        return None
    s2 = re.sub(r'(\d)(st|nd|rd|th)\b', r'\1', s)
    for f in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(s2, f).date()
        except ValueError:
            pass
    m = re.fullmatch(r'(\d{1,2})/(\d{1,2})', s2)           # 12/4: this year
    if m:
        return datetime.date((today or today_here()).year, int(m.group(1)), int(m.group(2)))
    raise ValueError('not a date')


def today_here():

    t = os.environ.get('SHEET_TODAY', '').strip()
    if t:
        return datetime.date.fromisoformat(t)
    return datetime.date.today()


def _empty_tab():
    return {'headers': [], 'rows': []}


def sort_tabs(tabs, day):


    P = tabs.get('Plan') or _empty_tab()
    G = tabs.get('Program') or _empty_tab()
    ph, gh = P['headers'], G['headers']
    pci, gci = _cols(ph), _cols(gh)
    dated, undated, bad_date = {}, [], []
    for rn, row in enumerate(P['rows'], 2):
        if _blank(row):
            continue
        d = _cell(row, pci['date'])
        try:
            dd = parse_date(d, day)
        except ValueError:
            bad_date.append((rn, row, d))
            continue
        if dd is None:
            undated.append((rn, row))
        else:
            dated.setdefault(dd.isoformat(), []).append((rn, row))
    days, no_day = [], []
    for rn, row in enumerate(G['rows'], 2):
        if _blank(row):
            continue
        lab = _cell(row, gci['day'])
        if not lab:
            no_day.append((rn, row))
            continue
        wd = weekday_of(lab)
        key = WEEKDAYS[wd] if wd is not None else re.sub(r'\s+', ' ', lab)
        g = next((x for x in days if (x[1] is not None and x[1] == wd) or (x[1] is None and wd is None and
                                                                           x[0].lower() == key.lower())), None)
        if g is None:
            g = [key, wd, []]
            days.append(g)
        g[2].append((rn, row))
    left_out = []
    for rn, row, d in bad_date:
        nm = _ascii(_cell(row, pci['ex']))
        left_out.append('Plan row %d%s: date "%s" is not a date (write it as %s)' % (
            rn, (' (%s)' % nm[:20]) if nm else '', d[:20], day.isoformat()))
    for rn, row in no_day:
        nm = _ascii(_cell(row, gci['ex']))
        left_out.append('Program row %d%s: no day (a weekday such as Mon, or a label such as "Day A")' % (
            rn, (' (%s)' % nm[:20]) if nm else ''))
    iso = day.isoformat()
    wd_today = day.weekday()
    prog_today = next((g for g in days if g[1] == wd_today), None)
    if dated.get(iso):
        source, label, rows, tab, hd = 'plan', 'plan for %s' % iso, dated[iso], 'Plan', ph
    elif undated:
        source, label, rows, tab, hd = 'plan', 'plan (undated rows)', undated, 'Plan', ph
    else:
        source, label, rows, tab, hd = 'nothing', 'nothing', [], '', []
    items, bad = _check_numbered(hd, rows) if rows else ([], [])
    left_out = ['%s %s' % (tab, b) for b in bad] + left_out
    other = []
    for k, rs in sorted(dated.items()):
        if k >= iso and rs is not rows:
            other += ['Plan %s (for %s)' % (b, k) for b in _check_numbered(ph, rs)[1]]
    if undated and undated is not rows:
        other += ['Plan %s (undated)' % b for b in _check_numbered(ph, undated)[1]]
    for g in days:
        if g[2] is not rows:
            other += ['Program %s (%s)' % (b, g[0]) for b in _check_numbered(gh, g[2])[1]]
    return dict(source=source, label=label, day=iso, weekday=WEEKDAYS[wd_today], items=items, left_out=left_out,
                other_problems=other, plan_dated=dated, plan_undated=undated, plan_bad_date=bad_date,
                program_days=days, program_no_day=no_day, program_today=prog_today[2] if prog_today else [])


def has_program_rows(view, day):

    wd = day.weekday()
    return any(g[1] == wd and g[2] for g in (view.get('program_days') or []))


def plan_on(raw_or_view, day):


    tabs = raw_or_view.get('tabs') or {}
    return sort_tabs(tabs, day)['source'] == 'plan'


def next_training_day(view, today, done_today=False):


    for i in range(0 if not done_today else 1, 8):
        d = today + datetime.timedelta(days=i)
        if has_program_rows(view, d):
            return {'date': d.isoformat(), 'weekday': WEEKDAYS[d.weekday()], 'has_plan': plan_on(view, d)}
    return None


def plan_id(items, label='', day=''):
    """The id of what applies: its rows, where they come from and the day, so the stick's "plan changed" logic sees a
    new day or an emptied plan even when the exercises are the same."""
    # A nonempty variation belongs to its ordered row. Omit empty values for pre-variation ids.
    items = [{k: v for k, v in it.items() if k != 'variation' or v} for it in items]
    return hashlib.sha256(json.dumps([items, label, day], sort_keys=True).encode()).hexdigest()[:8]


def _read_tabs(w):


    import concurrent.futures

    def one(t):
        try:
            h, r = w.read(t)
        except SheetError as e:
            if 'no such tab' not in str(e):
                raise
            h, r = [], []          # a tab not made yet (before `sheet.py ensure`): empty
        return {'headers': h, 'rows': r}

    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        futs = {t: ex.submit(one, t) for t in ('Plan', 'Program')}
        return {t: f.result() for t, f in futs.items()}


def _view(raw, day):
    """What applies on `day` from a read of both tabs (fresh or the copy kept)."""
    s = sort_tabs(raw['tabs'], day)
    return dict(s, ok=True, read=raw['read'], writer=raw.get('writer'), test=raw.get('test', False), tabs=raw['tabs'],
                id=plan_id(s['items'], s['label'], s['day']))


def plan(fresh=False, today=None):
    """What applies today (todays_plan's rule), from the Plan and Program tabs read through a copy at most
    PLAN_CACHE_S old. The copy keeps both tabs as read, so what applies is worked out for the day it is asked on (a
    copy read before midnight gives the new day's rows after it). Never raises."""
    day = today or today_here()
    cached = _load('plan.json', None)
    if cached and 'tabs' not in cached:
        cached = None
    if cached and not fresh and time.time() - cached.get('read', 0) < PLAN_CACHE_S:
        return _view(cached, day)
    w = writer()
    if not w:
        if cached:
            return dict(_view(cached, day), stale=True, error='no sheet address now')
        return dict(ok=False, error='no sheet address yet', items=[], left_out=[])
    try:
        tabs = _read_tabs(w)
    except SheetError as e:
        note_status(last_plan_try=time.time(), last_plan_error=str(e))
        if cached and cached.get('writer') == w.ident:
            return dict(_view(cached, day), stale=True, error=str(e))
        return dict(ok=False, error=str(e), items=[], left_out=[])
    raw = dict(ok=True, read=int(time.time()), writer=w.ident, test=w.test, tabs=tabs)
    out = _view(raw, day)
    before = _view(cached, day) if cached else None
    if not before or before['id'] != out['id'] or before['left_out'] != out['left_out']:
        log('plan read: %s, %d exercises%s' % (out['label'], len(out['items']),
                                              ('; left out: ' + ' | '.join(out['left_out'])) if out['left_out'] else ''))
    _save('plan.json', raw)
    note_status(last_plan_read=out['read'], last_plan_error='')
    return out


def todays_plan(fresh=False, today=None):


    return plan(fresh, today)


def plan_issues(view):
    """Only Plan problems affecting delivery. Program rows never go to the stick."""
    return [reason for reason in view.get('left_out', []) if reason.startswith('Plan ')]


def plan_for_stick(fresh=False, today=None, *, capacity=LEGACY_PLAN, resume=False):
    """Return a complete plan or an explicit refusal. Old firmware trusts ok and the ID
    even when it has silently stopped reading after item 16. Never send it a prefix."""
    p = plan(fresh, today)
    if not p.get('ok'):
        return dict(ok=False, why=p.get('error', '?'))
    issues = plan_issues(p)
    if issues:
        return dict(ok=False, why='Check Plan in Today', left_out=len(issues))
    n = len(p['items'])
    if n > (MAX_PLAN if capacity == MAX_PLAN else LEGACY_PLAN):
        return dict(ok=False, why='Plan over 16 rows', left_out=n - LEGACY_PLAN)
    out = {'ok': True, 'id': p['id'], 'read': p['read'], 'stale': bool(p.get('stale')),
           'left_out': 0,
           'items': [{k: v for k, v in it.items() if v is not None and k != 'variation'} for it in p['items']],
           'from': p['label'], 'day': p['day']}
    if capacity == MAX_PLAN:
        out['count'] = n
        # A legacy JSON write and its progress write could succeed independently.
        # Only recovery clients understand this field. Keep the complete plan ID
        # unchanged and include variations in both hashes, even on repeated rows.
        if resume and n >= LEGACY_PLAN:
            out['prefix_id'] = plan_id(p['items'][:LEGACY_PLAN], p['label'], p['day'])
    if len(json.dumps(out).encode()) > PLAN_REPLY_BYTES:
        return dict(ok=False, why='Plan reply too big')
    _today('record_plan', p)
    return out


def _fresh_slot():


    try:
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        with open(_state('plan-fresh.lock'), 'a') as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            last = float(_load('plan-fresh.json', {}).get('at') or 0)
            now = time.time()
            if 0 <= now - last < STICK_FRESH_MIN_S:
                return False
            _save('plan-fresh.json', {'at': now})
            return True
    except (OSError, ValueError, TypeError):
        return False


def plan_for_stick_asked(fresh=False, today=None, *, capacity=LEGACY_PLAN, resume=False):
    """What /lift/plan answers a stick's ask: fresh=True (the stick sends fresh=1 after a press on it, and right after a
    set has been sent) reads the Plan tab now instead of the 30 s copy, at most once in STICK_FRESH_MIN_S seconds; else
    as plan_for_stick(). A stick that does not send it is answered as before."""
    return plan_for_stick(fresh=bool(fresh) and _fresh_slot(), today=today, capacity=capacity, resume=resume)

# ------------------------------------------------------------------ for other programs (a later connector)
# Plain functions another Python program can call (import sheet). Each raises SheetError when there is no address or
# the door refuses; none prints anything or shows the address.
def _need():
    w = writer()
    if not w:
        raise SheetError('no sheet address yet')
    return w


def read_table(table):
    """A tab as a list of dicts by header name (values as shown in the sheet)."""
    headers, rows = _need().read(table)
    return [dict(zip(headers, r)) for r in rows]


def read_sets():
    return live(read_table('Sets'))


def read_reps(recording=None):
    rows = live(read_table('Reps'))
    return [r for r in rows if recording is None or r.get('Recording') == recording]


def read_plan(fresh=True):
    """The plan as checked here: {ok, items, left_out, read, id} (the same the stick gets)."""
    return plan(fresh)


def safe_text(v):


    if isinstance(v, str) and v[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + v
    return v


SAID = 'said: '       # a person's or the AI's note on a set, after the stick's own words in the Sets row's Note


def split_note(n):
    """(the stick's own words, what a person or the AI said) from a Sets row's Note."""
    n = n or ''
    if n.startswith(SAID):
        return '', n[len(SAID):]
    base, sep, said = n.partition(' | ' + SAID)
    return base, said


def correct_set(recording, exercise=None, weight=None, note=None, reps=None):


    w = _need()
    values = {}
    if exercise is not None:
        values['Exercise'] = safe_text(exercise)
    if weight is not None:
        values['Weight (lb)'] = weight
    if reps is not None:

        hit = [r for r in read_table('Sets') if r.get('Recording') == recording]
        ex = exercise if exercise is not None else (hit[0].get('Exercise') if hit else '')
        label_set(recording, reps, ex or '', 'the coach (correct_set)')
    if not values and note is None:
        return (1 if reps is not None else 0), 0
    with Locked():
        svalues = dict(values)
        if note is not None:
            hit = [r for r in read_table('Sets') if r.get('Recording') == recording]
            if hit:
                base, _ = split_note(hit[0].get('Note', ''))
                said = (SAID + note) if note else ''
                svalues['Note'] = safe_text((base + ' | ' + said) if base and said else (base or said))
        if not svalues:
            return 0, 0
        ns = w.update('Sets', {'Recording': recording}, svalues)
        nr = w.update('Reps', {'Recording': recording}, values) if values else 0
    spawn_replay()                 # the replay says what the corrected row says
    return ns, nr


def correct_queued(recording, exercise=None, weight=None):


    with Locked():
        q = _load('queue.json', [])
        for it in q:
            if it['name'] == recording:
                if exercise is not None:
                    it['exercise'] = exercise
                if weight is not None:
                    it['weight'] = weight
                _save('queue.json', q)
                return True
    return False


def queue_names():
    """The names of the recordings waiting in the queue (for the coach connector's stick_status)."""
    return [x['name'] for x in _load('queue.json', [])]


def queue_problem():
    """Why the first set in the queue has not been written (its last error), or ''."""
    q = _load('queue.json', [])
    return (q[0].get('last_error') or '') if q else ''


# A person can delete a set that was not a real one (a press in a pocket, a test): on the Today page, by telling the
# coach, or at the terminal. ONE fact is kept, in the state folder beside sent.json: deleted.json, {recording: {at, by,
# what, sheet, rows}}, written under Locked. "by" is where it was done (BY_*); "what" is the set as it was (date, time,
# exercise, weight, reps); "sheet" is "waiting" until its rows are out of the sheet, then "removed"; "rows" are its
# Sets and Reps rows as they were when they were taken out (for a put-back when its recording cannot be read). The
# recording's files in lift/ and its replay are never removed or changed. Everything that writes a set's rows (ingest,
# flush, push, reread, recount, learn-sync, the replay job, backfill) leaves a deleted recording out, and everything
# that reads the sets for a person or a coach (the Today page, the replay index, the coach connector, history.py)
# leaves it out too. A deleted recording is not evidence: the learning session reads this file (README).
DELETED = 'deleted.json'
BY_PAGE, BY_COACH, BY_TERMINAL = 'on the Today page', 'by the coach', 'at the terminal'


def deleted_sets():
    """{recording: fact} of every deleted set (an empty dict when none)."""
    d = _load(DELETED, {})
    return d if isinstance(d, dict) else {}


def is_deleted(rec):
    return bool(rec) and str(rec).strip() in deleted_sets()


def live(rows):
    """Sets or Reps rows (dicts) without those of deleted recordings."""
    d = deleted_sets()
    rows = list(rows)
    return [r for r in rows if str(r.get('Recording', '')).strip() not in d] if d else rows


def _names_on_service():
    out = set()
    for d in {LIFT, os.path.join(LIFT, 'fixtures'), os.environ.get('LIFT_DIR', LIFT)}:
        try:
            out |= {f[:-4] for f in os.listdir(d) if f.endswith('.bin') and REC_RE.match(f[:-4])}
        except OSError:
            pass
    return out


def known_recording(name, sheet_rows=()):


    name = os.path.splitext(os.path.basename(str(name or '').strip()))[0]
    if not name or not REC_RE.match(name):
        return None
    names = _names_on_service() | set(queue_names()) | set(deleted_sets())
    for dest in _load('sent.json', {}).values():
        names |= set(dest)
    names |= {str(r.get('Recording', '')).strip() for r in sheet_rows if str(r.get('Recording', '')).strip()}
    if name in names:
        return name
    hits = sorted(n for n in names if n.startswith(name + '-') or n.split('-')[0].lstrip('0') == name.lstrip('0'))
    if len(hits) > 1:
        raise ValueError('"%s" names several recordings (%s): give the full name' % (name, ', '.join(hits[:5])))
    return hits[0] if hits else None


def _what_of_row(row):
    return {'date': str(row.get('Date', '')), 'time': str(row.get('Time', '')), 'exercise': str(row.get('Exercise', '')),
            'weight': row.get('Weight (lb)', ''), 'reps': row.get('Reps', '')}


def _what(rec):
    """The set as it was, before its Sets row is read: the Today page's copy of it, else the recording's own label."""
    try:
        import today
        for f in sorted(os.listdir(os.path.join(today.TODAY_DIR, 'days')), reverse=True):
            kept = ((today._read(os.path.join(today.TODAY_DIR, 'days', f), {}) or {}).get('sets') or {}).get(rec)
            if kept and kept.get('row'):
                return _what_of_row(kept['row'])
    except Exception:  # noqa: BLE001 (never in the way of a delete)
        pass
    out = {'date': '', 'time': '', 'exercise': '', 'weight': '', 'reps': ''}
    p = recording_path(rec)
    if p:
        try:
            h, res, lb = liftfiles.read(open(p, 'rb').read())
            if h['start_epoch']:
                t = datetime.datetime.fromtimestamp(h['start_epoch'])
                out.update(date=t.strftime('%Y-%m-%d'), time=t.strftime('%H:%M'))
            if lb:
                out.update(exercise=lb.get('exercise') or '', weight='' if lb.get('weight') is None else lb['weight'])
            if res and res.get('worked_out'):
                out['reps'] = res['reps']
        except (OSError, ValueError):
            pass
    if not out['date']:
        m = re.match(r'^\d+-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})', rec)
        if m:
            out.update(date='%s-%s-%s' % m.groups()[:3], time='%s:%s' % m.groups()[3:])
    return out


def _kept_row(table, row):
    return {h: row[h] for h in TABLES[table]['headers'] if h in row}


def delete_set(rec, by, now=True, wait=180):
    """Deletes one set (rec: its full name, from known_recording): the fact is kept, the set leaves the queue if it waits
    there, and (now) its Sets row and every Reps row leave the sheet; otherwise that happens at the next sheet.py run
    that sends sets (flush) or `sheet.py deleted-sync`. A second delete changes nothing. Returns dict(recording, already,
    was_queued, what, line)."""
    with Locked(wait):
        d = deleted_sets()
        already = rec in d
        q = _load('queue.json', [])
        was_queued = any(x['name'] == rec for x in q)
        if was_queued:
            _save('queue.json', [x for x in q if x['name'] != rec])
        if not already:
            d[rec] = dict(at=int(time.time()), by=by, what=_what(rec), sheet='waiting')
            _save(DELETED, d)
            log('%s deleted %s%s' % (rec, by, ' (it was waiting in the queue: never sent)' if was_queued else ''))
    line = 'deleted already' if already else 'deleted'
    if now:
        try:
            line += '; ' + sync_deleted(rec)
        except (SheetError, NotImplementedError) as e:
            line += '; not out of the sheet yet (%s): it is taken out with the next set sent' % e
    return dict(recording=rec, already=already, was_queued=was_queued, what=deleted_sets().get(rec, {}).get('what') or {},
                line=line)


def sync_deleted(only=None):
    """Takes the rows of deleted sets out of the sheet where that has not happened yet. A short line."""
    w = writer()
    if not w:
        return 'no sheet address yet: out of the sheet once it is connected'
    with Locked():
        return _sync_deleted_locked(w, only)


def _sync_deleted_locked(w, only=None):
    d = deleted_sets()
    todo = [r for r, v in d.items() if v.get('sheet') != 'removed' and (only is None or r == only)]
    if not todo:
        return 'out of the sheet already' if only else 'nothing to take out of the sheet'
    sets, reps = read_table('Sets'), read_table('Reps')
    lines = []
    for rec in todo:
        v = d[rec]
        ms = [r for r in sets if str(r.get('Recording', '')).strip() == rec]
        mr = [r for r in reps if str(r.get('Recording', '')).strip() == rec]
        if ms or mr:                      # kept BEFORE anything is taken out, for a put-back
            keep = v.setdefault('rows', {})
            if ms and not keep.get('Sets'):
                keep['Sets'] = [_kept_row('Sets', r) for r in ms]
            if mr and not keep.get('Reps'):
                keep['Reps'] = [_kept_row('Reps', r) for r in mr]
            if ms:
                v['what'] = _what_of_row(ms[0])
            _save(DELETED, d)
        # the door removes rows only by two columns at least (sheet/Code.gs, "delete"): the recording and its date as
        # shown, so no call can touch another set's rows
        ns = sum(w.delete('Sets', {'Recording': rec, 'Date': dt}) for dt in sorted({str(r.get('Date', '')) for r in ms}))
        nr = sum(w.delete('Reps', {'Recording': rec, 'Date': dt}) for dt in sorted({str(r.get('Date', '')) for r in mr}))
        v['sheet'] = 'removed'
        v['removed'] = dict(at=int(time.time()), sets=ns, reps=nr)
        _save(DELETED, d)
        msg = '%s out of the sheet: %d Sets row%s, %d Reps row%s%s' % (
            rec, ns, '' if ns == 1 else 's', nr, '' if nr == 1 else 's', ' (none was there)' if not ns + nr else '')
        log(msg)
        lines.append(msg)
    return '\n'.join(lines)


def restore_set(rec, by, now=True, wait=180):


    with Locked(wait):
        d = deleted_sets()
        v = d.pop(rec, None)
        if v is None:
            return dict(recording=rec, was_deleted=False, queued=False, line='not deleted: nothing to put back')
        rows = v.get('rows') or {}
        path = recording_path(rec)
        item = None
        if path or rows.get('Sets') or rows.get('Reps'):
            sr = (rows.get('Sets') or [{}])[0]
            item = dict(name=rec, path=path or '', added=time.time(), tries=0, restored=True)
            if str(sr.get('Exercise', '')).strip():
                item['exercise'] = str(sr['Exercise']).strip()
            try:
                item['weight'] = float(sr['Weight (lb)']) if str(sr.get('Weight (lb)', '')).strip() else None
            except ValueError:
                pass
            if item.get('weight') is None:
                item.pop('weight', None)
            _, said = split_note(sr.get('Note', ''))
            keep = {k: x for k, x in (('said', said), ('actual', str(sr.get('Actual reps', '')).strip())) if x}
            if keep:
                item['keep'] = keep
            if rows.get('Sets') or rows.get('Reps'):
                item['rows'] = rows
            q = [x for x in _load('queue.json', []) if x['name'] != rec]
            q.append(item)
            _save('queue.json', q)
        _save(DELETED, d)
        log('%s put back %s%s' % (rec, by, '' if item else ' (no recording and no rows kept: nothing to write)'))
    line = 'put back' + ('' if item else '; nothing to write: its recording is not on the service and no rows were kept')
    if now and item:
        out = flush()
        line += '; ' + out.replace('\n', '; ')
        if 'Sets row' in out:
            if path:
                take_answer(path)          # an answer the recording carries that is not known yet (normally known)
            spawn_replay()
    return dict(recording=rec, was_deleted=True, queued=bool(item), line=line)


def _item_rows(it, arrival=None):
    """(set row, rep rows) for a queue item: counted from its recording (rows_for); for a set being put back whose
    recording is not here or cannot be read, the rows kept at its delete. Then what a person said is kept."""
    kept = it.get('rows') or {}
    try:
        if not it.get('path') or not os.path.exists(it['path']):
            raise OSError('its file is gone')
        srow, rrows = rows_for(it['path'], it['name'], it.get('exercise'), it.get('weight'), it.get('cal', False),
                               arrival=arrival)
    except (OSError, ValueError):
        if not (kept.get('Sets') or kept.get('Reps')):
            raise
        srow = dict((kept.get('Sets') or [{}])[0])
        srow.setdefault('Recording', it['name'])
        srow.pop('Replay', None)        # the replay job writes it again
        rrows = [dict(r) for r in kept.get('Reps') or []]
    keep = it.get('keep') or {}
    if keep.get('said'):
        base, _ = split_note(srow.get('Note', ''))
        srow['Note'] = safe_text((base + ' | ' + SAID + keep['said']) if base else SAID + keep['said'])
    if keep.get('actual') and not str(srow.get('Actual reps', '')).strip():
        srow['Actual reps'] = keep['actual']
    return srow, rrows


UNDATED = 'undated'


def _drop_plan_copy():
    try:
        os.remove(_state('plan.json'))
    except OSError:
        pass


def write_plan(items, date=None):


    w = _need()
    day = None if date == UNDATED else (date or today_here())
    with Locked():
        try:
            headers, rows = w.read('Plan')
        except SheetError as e:
            if 'no such tab' not in str(e):
                raise
            headers, rows = [], []
        ci = _cols(headers)
        if sum(str(h).strip().lower() == 'variation' for h in headers) > 1:
            raise SheetError('The Plan tab has more than one Variation column.')
        variation_header = headers[ci['variation']] if ci['variation'] is not None else 'Variation'
        keep = []
        for row in rows:
            if _blank(row):
                continue
            try:
                d = parse_date(_cell(row, ci['date']), day or today_here())
            except ValueError:
                d = 'unreadable'
            if d == day:
                continue
            keep.append({h: v if h == variation_header else safe_text(v) for h, v in zip(headers, row) if str(h).strip()})
        stamp = day.isoformat() if day else ''
        new = []
        for r in items:
            row = dict({k: safe_text(v) for k, v in r.items() if k != 'Variation'}, Date=stamp)
            variation = variation_text(r.get('Variation', ''))
            if variation:
                row[variation_header] = variation
            new.append(row)
        if not headers:
            w.ensure({'Plan': dict(headers=TABLES['Plan']['headers'])})
        elif ci['variation'] is None and any(variation_header in r for r in new):
            w.ensure({'Plan': dict(headers=['Date', 'Variation'])})
        for r in keep + new:
            if r.get(variation_header):
                # Both sheet doors interpret a leading apostrophe as text. Preserve even a
                # literal apostrophe and numeric or date-like descriptions across replacements.
                r[variation_header] = "'" + str(r[variation_header])
        w.replace('Plan', keep + new)
        _drop_plan_copy()
    return len(new)


def read_program():
    """The Program tab: {'headers', 'rows'} as shown, and 'days': [(label, weekday 0-6 or None, items, left_out)] in
    the order the days first appear (rows checked as plan rows are)."""
    tabs = _read_tabs(_need())
    s = sort_tabs(tabs, today_here())
    hd = tabs['Program']['headers']
    days = [(lab, wd) + _check_numbered(hd, rs) for lab, wd, rs in s['program_days']]
    return dict(tabs['Program'], days=days, no_day=[x for x in s['left_out'] if x.startswith('Program ')])


def write_program(items):
    """Replaces the Program tab WHOLE with these rows (dicts by header name: Day, Exercise, Weight (lb), Sets, Reps,
    Limit (%), Note, Progression, optional Variation). The door appends missing columns (it adds a
    header a row names). The copy kept here is dropped so the next read is fresh. Returns the number of rows."""
    w = _need()
    rows = []
    for item in items:
        row = {k: safe_text(v) for k, v in item.items() if k != 'Variation'}
        variation = variation_text(item.get('Variation', ''))
        if variation:
            row['Variation'] = "'" + variation  # keep dates and leading apostrophes literal, as on Plan
        rows.append(row)
    with Locked():
        try:
            n = w.replace('Program', rows)
        except SheetError as e:
            if 'no such tab' not in str(e):
                raise
            w.ensure({'Program': TABLES['Program']})
            n = w.replace('Program', rows)
        _drop_plan_copy()
    return n


# Three sections, each a run of rows (one paragraph a row) with the date its text last changed; a section replaced


# a hand edit, dated the day it is first seen; its Changed cells are written by a background job (`profile-dates`), or

# as About me with no date, and a write is refused with a sentence saying to run the migration.
PROFILE_SECTIONS = list(guide.PROFILE_ORDER)
PROFILE_KEYS = dict(guide.PROFILE_KEYS)                 # name -> the coach's key (about_me, goals, program_notes)
PROFILE_NAMES = {v: k for k, v in PROFILE_KEYS.items()}
PROFILE_OLD = 'About me'
PROFILE_MAX = 20000                                     # letters in one section
PROFILE_STATE = 'profile.json'
PROFILE_NOT_MOVED = ('The Profile tab still has its old single "About me" column, so nothing was written. The home '
                     'server\'s keeper moves it once with: python3 sheet.py profile-migrate (it keeps every paragraph '
                     'as "About me").')


class ProfileNotMoved(SheetError):
    """A write to the Profile tab before `profile-migrate` has run."""


def section_name(cell):
    """A Section cell (or a coach's key) -> the section's name: blank is About me; one of the three in any case and
    spacing is that one; anything else a person typed is kept as typed (spaces tidied)."""
    s = re.sub(r'\s+', ' ', str(cell or '')).strip()
    if not s:
        return PROFILE_SECTIONS[0]
    if s in PROFILE_NAMES:
        return PROFILE_NAMES[s]
    for n in PROFILE_SECTIONS:
        if s.lower() == n.lower():
            return n
    return s


def profile_paras(text):
    """A section's text -> its paragraphs (blank lines split them; each is one row)."""
    return [p.strip() for p in re.split(r'\n\s*\n', text or '') if p.strip()]


def _pdate(cell):
    """A Changed or Ended cell as shown -> YYYY-MM-DD, or '' when blank or not a date."""
    try:
        d = parse_date(cell)
    except ValueError:
        return ''
    return d.isoformat() if d else ''


def _phash(paras):
    return hashlib.sha256('\n\n'.join(paras).encode()).hexdigest()[:16]


def parse_profile(rows):
    """The Profile tab as dicts by header name -> {'layout': 'new' | 'old' | 'none', 'current': {name: {'paras',
    'changed' (the latest date of its rows, or ''), 'rows'}} in tab order, 'earlier': [{'section', 'changed', 'ended',
    'paras', 'rows'}] newest first}. A row with no text is skipped. In the old layout (an "About me" column, before
    the migration), each of its cells is an About me paragraph with no date."""
    heads = set()
    for r in rows:
        heads |= set(r)
    layout = 'old' if PROFILE_OLD in heads else 'new' if heads else 'none'
    cur, early = {}, {}
    for r in rows:
        text = str(r.get('Text', '') or '').strip()
        if text:
            name = section_name(r.get('Section'))
            changed = str(r.get('Changed', '') or '').strip()
            ended = str(r.get('Ended', '') or '').strip()
        else:
            text = str(r.get(PROFILE_OLD, '') or '').strip()
            if not text:
                continue
            name, changed, ended = PROFILE_SECTIONS[0], '', ''
        if not ended:
            c = cur.setdefault(name, {'paras': [], 'changed': '', 'rows': []})
            c['paras'].append(text)
            c['rows'].append(r)
            c['changed'] = max(c['changed'], _pdate(changed))
        else:
            e = early.setdefault((name, _pdate(changed) or changed, _pdate(ended) or ended),
                                 {'section': name, 'changed': _pdate(changed), 'ended': _pdate(ended) or ended,
                                  'paras': [], 'rows': []})
            e['paras'].append(text)
            e['rows'].append(r)
    earlier = sorted(early.values(), key=lambda e: e['ended'], reverse=True)     # stable: tab order within a day
    return {'layout': layout, 'current': cur, 'earlier': earlier}


def _profile_dates(ident, cur, today=None):


    today = (today or today_here()).isoformat()
    st = _load(PROFILE_STATE, {})
    mine = st.setdefault(ident or '-', {})
    dates, hand, dirty = {}, [], False
    for n in list(cur) + [n for n in mine if n not in cur]:
        paras = cur[n]['paras'] if n in cur else []
        h = _phash(paras)
        k = mine.get(n)
        tab = cur[n]['changed'] if n in cur else ''
        if k is None:
            if not paras:
                continue
            mine[n] = {'hash': h, 'date': tab}
            dirty = True
            dates[n] = tab
        elif k.get('hash') != h:
            mine[n] = {'hash': h, 'date': today}
            dirty = True
            hand.append(n)
            dates[n] = today
        else:
            dates[n] = k.get('date') or tab
    if dirty:
        try:
            _save(PROFILE_STATE, st)
        except OSError:
            pass
    if hand:
        log('profile: changed by hand, first seen today: %s' % ', '.join('"%s"' % n for n in hand))
    return dates, hand


def _profile_note_written(ident, name, paras, date):
    st = _load(PROFILE_STATE, {})
    st.setdefault(ident or '-', {})[name] = {'hash': _phash(paras), 'date': date}
    _save(PROFILE_STATE, st)


def _stale_dates(cur, dates):

    return [n for n in cur if dates.get(n) and any(_pdate(r.get('Changed')) != dates[n] for r in cur[n]['rows'])]


def profile_view(rows, w=None, fix_dates=True):
    """The Profile tab (dicts by header name, [] when there is none) as the coach and the Today page take it:
    {'sections': [{'section', 'key' (about_me / goals / program_notes, None for a person's own), 'text', 'paragraphs',
    'letters', 'changed' (YYYY-MM-DD or None)}] (the three always, in order, then a person's own), 'earlier':
    [{'section', 'changed', 'ended', 'text', 'letters'}] newest first, 'layout'}. A hand edit seen here is dated today
    and, with fix_dates and a writer, the tab's Changed cells are written in the background."""
    p = parse_profile(rows)
    w = w if w is not None else writer()
    dates, _ = _profile_dates(w.ident if w else '', p['current'])
    if fix_dates and w and _stale_dates(p['current'], dates) and not os.environ.get('SHEET_NO_SYNC'):
        spawn('profile-dates')
    out = []
    for n in PROFILE_SECTIONS + [n for n in p['current'] if n not in PROFILE_SECTIONS]:
        c = p['current'].get(n, {'paras': []})
        text = '\n\n'.join(c['paras'])
        out.append({'section': n, 'key': PROFILE_KEYS.get(n), 'text': text, 'paragraphs': len(c['paras']),
                    'letters': len(text), 'changed': (dates.get(n) or None) if c['paras'] else None})
    early = [{'section': e['section'], 'changed': e['changed'] or None, 'ended': e['ended'] or None,
              'text': '\n\n'.join(e['paras']), 'letters': len('\n\n'.join(e['paras']))} for e in p['earlier']]
    return {'sections': out, 'earlier': early, 'layout': p['layout']}


def read_profile(w=None):
    """The Profile tab read now, as profile_view gives it (a tab not made yet reads as three empty sections)."""
    w = w or _need()
    try:
        headers, rows = w.read('Profile')
    except SheetError as e:
        if 'no such tab' not in str(e):
            raise
        headers, rows = [], []
    return profile_view([dict(zip(headers, r)) for r in rows], w)


def _keep_row(d, headers):


    return {h: ("'" + v if h in ('Changed', 'Ended') and isinstance(v, str) and v and v[:1] != "'" else safe_text(v))
            for h in headers if str(h).strip() for v in [d.get(h, '')]}


def write_profile(section, text, by=''):
    """Replaces ONE section's current text (section: "about_me" / "goals" / "program_notes" or its name). The same
    paragraphs as now: nothing is written and the date does not move. A different text: the former rows stay in the tab
    with Ended = today and the new rows get Changed = today; '' ends the section (it then reads as empty). A text written
    earlier today is replaced and not kept. The other
    sections' rows are written back as they were (with their Changed brought up to date after a hand edit). Returns
    {'written', 'section', 'paragraphs', 'letters', 'changed', 'kept_earlier'}. ValueError for an unknown section or a
    text over PROFILE_MAX letters; ProfileNotMoved before the migration."""
    name = section_name(section)
    if not str(section or '').strip() or name not in PROFILE_SECTIONS:
        raise ValueError('section must be one of %s' % ', '.join('"%s"' % PROFILE_KEYS[n] for n in PROFILE_SECTIONS))
    text = text or ''
    if len(text) > PROFILE_MAX:
        raise ValueError('at most %d letters in one section (got %d)' % (PROFILE_MAX, len(text)))
    paras = profile_paras(text)
    w = _need()
    today = today_here().isoformat()
    with Locked():
        try:
            headers, raw = w.read('Profile')
        except SheetError as e:
            if 'no such tab' not in str(e):
                raise
            headers, raw = [], []
        if PROFILE_OLD in headers:
            raise ProfileNotMoved(PROFILE_NOT_MOVED)
        if not [h for h in headers if str(h).strip()]:
            w.ensure({'Profile': TABLES['Profile']})
            headers, raw = list(TABLES['Profile']['headers']), []
        headers = list(headers) + [h for h in TABLES['Profile']['headers'] if h not in headers]
        p = parse_profile([dict(zip(headers, r)) for r in raw])
        dates, _ = _profile_dates(w.ident, p['current'])
        cur = p['current'].get(name)
        if (cur['paras'] if cur else []) == paras:
            return {'written': False, 'section': name, 'paragraphs': len(paras), 'letters': len('\n\n'.join(paras)),
                    'changed': (dates.get(name) or None) if paras else None, 'kept_earlier': 0}
        rows = []
        for n in PROFILE_SECTIONS + [n for n in p['current'] if n not in PROFILE_SECTIONS]:
            if n == name:
                rows += [{'Section': name, 'Text': safe_text(t), 'Changed': "'" + today, 'Ended': ''} for t in paras]
            elif n in p['current']:
                for d in p['current'][n]['rows']:
                    r = _keep_row(d, headers)
                    if dates.get(n) and _pdate(d.get('Changed')) != dates[n]:
                        r['Changed'] = "'" + dates[n]
                    rows.append(r)
        # (main session's review) a text written earlier today is replaced, not kept: an earlier version is a text
        # that stood at the start of a day, so a coach's second go in one chat leaves one earlier version, not two
        # (and two versions with the same two dates could not be told apart in the tab)
        same_day = bool(cur) and dates.get(name) == today
        ended = [] if same_day else [dict(_keep_row(d, headers), Ended="'" + today) for d in (cur['rows'] if cur else [])]
        rows += ended
        for e in p['earlier']:
            rows += [_keep_row(d, headers) for d in e['rows']]
        w.replace('Profile', rows)
        _profile_note_written(w.ident, name, paras, today)
    log('profile: "%s" written%s (%d paragraph%s, %d letters; %d former row%s kept)' % (
        name, (' by ' + re.sub(r'[^\w .:-]', '', str(by))[:40]) if by else '', len(paras),
        '' if len(paras) == 1 else 's', len('\n\n'.join(paras)), len(ended), '' if len(ended) == 1 else 's'))
    return {'written': True, 'section': name, 'paragraphs': len(paras), 'letters': len('\n\n'.join(paras)),
            'changed': today if paras else None, 'kept_earlier': len(ended), 'same_day': same_day}


def profile_dates_sync(w=None):


    w = w or _need()
    n = 0
    with Locked():
        try:
            headers, raw = w.read('Profile')
        except SheetError as e:
            if 'no such tab' in str(e):
                return 0
            raise
        if PROFILE_OLD in headers or 'Changed' not in headers:
            return 0
        p = parse_profile([dict(zip(headers, r)) for r in raw])
        dates, _ = _profile_dates(w.ident, p['current'])
        for name in _stale_dates(p['current'], dates):
            for d in p['current'][name]['rows']:
                if _pdate(d.get('Changed')) == dates[name]:
                    continue
                match = {h: str(d.get(h, '')) for h in ('Section', 'Text', 'Changed', 'Ended') if h in headers}
                n += w.update('Profile', match, {'Changed': "'" + dates[name]})
    if n:
        log('profile: %d Changed cell%s brought up to date' % (n, '' if n == 1 else 's'))
    return n


def _col_letters(n):
    out = ''
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def profile_migrate(dry):
    """(`sheet.py profile-migrate [--dry-run]`) Moves the Profile tab from its one "About me" column to Section, Text,
    Changed, Ended: every paragraph becomes an About me row with Changed and Ended blank (the true date is not known),
    in the same order; a column a person added is kept after the four. The tab as it was is saved first to
    sheet/state/profile-before-<date>.json (mode 600). Never sorts a paragraph into Goals or Program notes. A second run
    finds the new columns and changes nothing. (lines, ok); the lines never hold the words."""
    w = _need()
    new = list(TABLES['Profile']['headers'])
    with Locked():
        try:
            headers, raw = w.read('Profile')
        except SheetError as e:
            if 'no such tab' not in str(e):
                raise
            return ['No Profile tab yet: nothing to move (it is made with the new columns when first written).'], True
        headers = list(headers)
        if PROFILE_OLD not in headers:
            if not [h for h in headers if str(h).strip()] and not dry:
                w.ensure({'Profile': TABLES['Profile']})
                return ['The Profile tab was empty: its new columns are written (%s).' % ', '.join(new)], True
            return ['The Profile tab already has the new columns (%s): nothing to do.' % ', '.join(new)], True
        extras = [h for h in headers if str(h).strip() and h not in new and h != PROFILE_OLD]
        heads = new + extras
        rows, letters = [], 0
        for r in raw:
            d = dict(zip(headers, list(r) + [''] * (len(headers) - len(r))))
            text = str(d.get('Text', '') or '').strip()
            if text:
                row = {h: d.get(h, '') for h in heads}
            else:
                text = str(d.get(PROFILE_OLD, '') or '').strip()
                if not text and not any(str(d.get(h, '')).strip() for h in extras):
                    continue
                row = dict({h: d.get(h, '') for h in extras}, Section=PROFILE_SECTIONS[0] if text else '', Text=text,
                           Changed='', Ended='')
            letters += len(text)
            rows.append(row)
        lines = ['Profile tab now: one "%s" column, %d row%s below the header, %d with text (%d letters in all)%s.' % (
            PROFILE_OLD, len(raw), '' if len(raw) == 1 else 's', sum(1 for r in rows if r['Text']), letters,
            ('; %d other column%s kept after the new ones' % (len(extras), '' if len(extras) == 1 else 's'))
            if extras else '')]
        lines.append('After: columns %s; every paragraph as Section "%s", Changed and Ended blank (date not known).'
                     % (', '.join(new), PROFILE_SECTIONS[0]))
        if dry:
            return lines + ['Dry run: nothing written.'], True
        base = 'profile-before-%s' % today_here().isoformat()
        name, k = base + '.json', 2
        while os.path.exists(_state(name)):
            name, k = '%s-%d.json' % (base, k), k + 1
        _save(name, {'saved': time.strftime('%Y-%m-%d %H:%M:%S'), 'headers': headers, 'rows': raw})
        height = max(len(raw), len(rows)) + 1
        values = [heads] + [[safe_text(r.get(h, '')) for h in heads] for r in rows]
        values += [[''] * len(heads) for _ in range(height - len(values))]
        ops = [{'op': 'set', 'table': 'Profile', 'a1': 'A1', 'values': values}]
        width = max(len(headers), max([len(r) for r in raw] or [0]))
        if width > len(heads):
            ops.append({'op': 'clear', 'table': 'Profile', 'a1': '%s1:%s%d' % (
                _col_letters(len(heads) + 1), _col_letters(width), height)})
        try:
            w.ops(ops)
        except NotImplementedError:
            return lines + ['Not done: the sheet\'s script is older than 2026-12-09 (no "ops"); deploy it first. The '
                            'tab as it was is saved in sheet/state/%s.' % name], False
        w.ensure({'Profile': TABLES['Profile']})
    log('profile: moved to sections (%d rows; the tab as it was in %s)' % (len(rows), name))
    return lines + ['Done. The tab as it was is saved in sheet/state/%s (mode 600).' % name], True


def stick_fetches():
    """When the stick last asked for its plan, as server.py records it (state file stick-seen.json, written by
    note_stick). {} when never."""
    return _load('stick-seen.json', {})


def note_stick(what, via, battery=None):
    """server.py calls this for each call the stick makes to it (directly at home, or passed on by the door): the time,
    what it was (plan, lift, context, note, event), the road (home or door) and the battery when the call says it.
    One small file, no body, nothing else. Never raises."""
    try:
        s = _load('stick-seen.json', {})
        now = int(time.time())
        s['last'] = dict(at=now, what=what, via=via)
        s[what] = dict(at=now, via=via)
        if battery is not None:
            s['battery'] = dict(at=now, percent=battery)
        _save('stick-seen.json', s)
    except Exception:
        pass


# ------------------------------------------------------------------ the command line
def find_recording(prefix):
    for d in (LIFT, os.path.join(LIFT, 'fixtures')):
        try:
            for f in sorted(os.listdir(d)):
                if f.startswith(prefix + '-') and f.endswith('.bin'):
                    return os.path.join(d, f)
        except OSError:
            pass
    return None


def ago(t):
    if not t:
        return 'never'
    s = time.time() - t
    return '%s (%s ago)' % (time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)),
                            '%d s' % s if s < 120 else '%d min' % (s / 60) if s < 7200 else '%.1f h' % (s / 3600))


def facts_words(fx):
    """The three facts of an exercise in a few plain lines (the command line's answer)."""
    ch = fx.get('on_changes') or []
    return '\n'.join([
        '%s:' % fx.get('exercise', ''),
        '  stick on: %s' % (fx.get('stick_on') or 'not stated (the Today page assumes a bar, or what the replays found)'),
        '  concentric is: %s%s' % (fx.get('concentric', 'up'), '' if fx.get('concentric_stated') else ' (not stated)'),
        '  starts with: %s' % (fx.get('starts') or 'not stated (until someone says, each set is read from its movement)')] +
        ['  stick moved from %s to %s on %s' % (c['was'], c['now'], c['day']) for c in ch])


def rename_columns(dry=False):
    """Asks the door to rename each column of RENAMED that the sheet still has under its old name. Reports per column:
    already renamed, renamed, nothing to rename (the new name is added when first written), a fault (both names), or
    to do by hand (the door does not know "rename" yet: the exact tab, header as it is and header to type). Never stops
    half way. Returns (lines, ok)."""
    w = _need()
    lines, ok, by_hand = [], True, []
    for table in RENAMED:
        try:
            heads = w.headers_now(table, fresh=True)
        except SheetError as e:
            lines.append('%s: not read (%s)' % (table, e))
            ok = False
            continue
        for new, old, st in column_states(table, heads):
            if st == 'new':
                lines.append('%s, "%s": already renamed' % (table, new))
            elif st == 'none':
                lines.append('%s, "%s": not in the tab under either name (added under the new name when first '
                             'written)' % (table, new))
            elif st == 'both':
                ok = False
                lines.append('%s, "%s": FAULT, the tab has it under both names: the new one is written; copy what the '
                             'old column "%s" holds where the new one is blank, then delete the old column' % (table, new, old))
            elif dry:
                lines.append('%s, "%s": to rename (now "%s")' % (table, new, old))
            elif by_hand:
                by_hand.append((table, old, new))
            else:
                try:
                    r = w.rename(table, old, new)
                    lines.append('%s, "%s": %s' % (table, new, 'renamed (was "%s")' % old if r['renamed'] else
                                                   'not renamed: %s' % (r.get('why') or 'the door said no')))
                    if not r['renamed']:
                        ok = False
                except NotImplementedError:
                    by_hand.append((table, old, new))
                except SheetError as e:
                    ok = False
                    lines.append('%s, "%s": not renamed (%s)' % (table, new, e))
    if by_hand:
        lines.append('The sheet\'s script does not know "rename" yet (its newer copy is not pasted). To do by hand, '
                     'one header cell each (sets arriving meanwhile go to the right column whichever name it has):')
        for table, old, new in by_hand:
            lines.append('  tab %s: the header "%s" -> type "%s"' % (table, old, new))
    if dry:
        lines.append('(dry run: nothing renamed)')
    return lines, ok


def _item_line(it):
    return '%s, %s, %d set%s%s, limit %s' % (
        it['exercise'], ('%g lb' % it['weight']) if it.get('weight') is not None else 'no weight', it['sets'],
        '' if it['sets'] == 1 else 's', (' of %d reps' % it['reps']) if it.get('reps') else '',
        'the stick\'s' if it.get('limit') is None else ('%d%%' % it['limit'] if it['limit'] else 'Off'))


def show_plan(p):
    """What applies today and why, then both tabs' state (rows by day)."""
    if not p.get('ok'):
        print('Plan: none (%s)' % p.get('error', p.get('why', '?')))
        return
    pt = len(p.get('program_today') or [])
    why = {'plan': 'the Plan tab has rows for today' if p['label'].startswith('plan for') else
           'the Plan tab has rows with no date (they apply every day until removed)',
           'nothing': 'no Plan rows for today and none undated: nothing planned%s' % (
               (' (the program has %d row%s for %s; it is never given to the stick: a coach writes the plan from it)'
                % (pt, '' if pt == 1 else 's', p.get('weekday'))) if pt else '')}
    print('Today %s (%s): the stick is given %s (%s)' % (p.get('day'), p.get('weekday'), p.get('label'),
                                                          why.get(p.get('source'), '?')))
    if not p.get('items'):
        print('  (no exercises: the stick works unlabelled)')
    for i, it in enumerate(p.get('items', []), 1):
        print('  %d. %s' % (i, _item_line(it)))
    for b in p.get('left_out', []):
        print('  LEFT OUT: ' + b)
    if 'plan_dated' not in p:
        return
    day = p['day']
    past = sorted(k for k in p['plan_dated'] if k < day)
    future = sorted(k for k in p['plan_dated'] if k > day)
    print('Plan tab: %d undated row%s%s; dated: today %d, later %s, past %s' % (
        len(p['plan_undated']), '' if len(p['plan_undated']) == 1 else 's',
        ' (set aside today: rows for today win)' if p['plan_undated'] and p['label'].startswith('plan for') else '',
        len(p['plan_dated'].get(day, [])),
        ', '.join('%s (%d)' % (k, len(p['plan_dated'][k])) for k in future) or 'none',
        ('%d day%s, not used' % (len(past), '' if len(past) == 1 else 's')) if past else 'none'))
    days = p.get('program_days') or []
    print('Program tab: %s' % ('empty' if not days and not p.get('program_no_day') else ', '.join(
        '%s %d' % (lab if wd is not None else '"%s" (a label)' % lab, len(rs)) for lab, wd, rs in days)))
    for b in p.get('other_problems', []):
        print('  bad row for another day: ' + b)


def show_program():
    r = read_program()
    if not r['days'] and not r['no_day']:
        print('Program: empty (%s)' % ('no tab yet: sheet.py ensure' if not r['headers'] else 'no rows'))
    for lab, wd, items, bad in r['days']:
        print('%s%s' % (lab, '' if wd is not None else ' (a label, not a weekday)'))
        for i, it in enumerate(items, 1):
            print('  %d. %s' % (i, _item_line(it)))
        for b in bad:
            print('  LEFT OUT: Program ' + b)
    for b in r['no_day']:
        print('LEFT OUT: ' + b)


def main(argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]

    def opt(k):
        return rest[rest.index(k) + 1] if k in rest and rest.index(k) + 1 < len(rest) else None

    if cmd == 'retry-uploads':
        if rest == ['--check']:
            print(len(uploads.due()))
        else:
            retry_uploads()
    elif cmd == 'ingest':
        print(ingest(rest[0]))
    elif cmd == 'flush':
        print(flush())
    elif cmd == 'plan':
        p = plan(fresh='--fresh' in rest)
        print('Read %s%s' % (ago(p.get('read')), ' (an older copy: %s)' % p.get('error') if p.get('stale') else ''))
        show_plan(p)
        if '--json' in rest:
            print(json.dumps(plan_for_stick()))
    elif cmd == 'program':
        try:
            show_program()
        except SheetError as e:
            print('Not read: %s' % e)
            return 1
    elif cmd == 'setup-replay':
        # A placement correction changes one page's captions and phase order. It should
        # never backfill rep cells, queue other pages or retrain an exercise.
        if len(rest) != 1 or not REC_RE.fullmatch(rest[0]):
            return 1
        rec = rest[0]
        with open(_state('replay.lock'), 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rows = [r for r in read_sets() if r.get('Recording') == rec]
            if len(rows) != 1:
                return 1
            ok, why = make_replay(rec, rows[0])
            log('%s setup replay: %s' % (rec, why))
            return 0 if ok else 1
    elif cmd == 'replay':
        if not rest:
            print('replay RECORDING|all [--force] [--dry-run]')
            return 1
        only = None if rest[0] == 'all' else os.path.splitext(os.path.basename(rest[0]))[0]
        if only and not REC_RE.match(only):
            hit = find_recording(only[:3]) if re.match(r'^[0-9]{1,5}$', only) else None
            only = os.path.splitext(os.path.basename(hit))[0] if hit else only
        for line in replay_job(only, '--force' in rest, '--dry-run' in rest):
            print(line)
    elif cmd == 'learn-from':
        print(learn_from(rest[0]))
    elif cmd == 'page-answer':
        print(page_answer_sync(rest[0]) if rest else 'page-answer RECORDING')
    elif cmd == 'learn-sync':
        print(learn_sync())
    elif cmd == 'unlabel':
        if not rest:
            print('unlabel RECORDING')
            return 1
        print(drop_label(os.path.splitext(os.path.basename(rest[0]))[0]))
    elif cmd == 'profile':
        try:
            v = read_profile()
        except SheetError as e:
            print('Not read: %s' % e)
            return 1
        if v['layout'] == 'old':
            print('The tab still has its old single "%s" column (python3 sheet.py profile-migrate moves it).' % PROFILE_OLD)
        for x in v['sections']:
            if not x['paragraphs']:
                print('%s: nothing written yet' % x['section'])
                continue
            print('%s: %s, %d letters in %d paragraph%s%s' % (
                x['section'], 'changed ' + x['changed'] if x['changed'] else 'date not known', x['letters'],
                x['paragraphs'], '' if x['paragraphs'] == 1 else 's', '' if x['key'] else ' (a section a person made)'))
            if '--text' in rest:
                print('  ' + x['text'].replace('\n', '\n  '))
        n = len(v['earlier'])
        print('Earlier versions kept in the tab: %d' % n)
        if '--text' in rest:
            for e in v['earlier']:
                print('  %s, changed %s, ended %s:' % (e['section'], e['changed'] or 'date not known', e['ended']))
                print('    ' + e['text'].replace('\n', '\n    '))
    elif cmd == 'profile-migrate':
        try:
            lines, ok = profile_migrate('--dry-run' in rest)
        except SheetError as e:
            print('Not done: %s' % e)
            return 1
        for line in lines:
            print(line)
        return 0 if ok else 1
    elif cmd == 'profile-dates':
        try:
            print('Changed cells written: %d' % profile_dates_sync())
        except SheetError as e:
            print('Not done: %s' % e)
            return 1
    elif cmd == 'profiles':
        p = profiles_for_stick()
        sys.path.insert(0, os.path.join(ESP32, 'lift'))
        import profile_wire
        for hx in p['profiles']:
            d = profile_wire.decode(bytes.fromhex(hx))
            print('%-32s learned %s from %d set%s, cycle %.2f s, %d bytes' % (
                d['name'], time.strftime('%Y-%m-%d %H:%M', time.localtime(d['learned_at'])) if d['learned_at'] else '?',
                d['n_sets'], '' if d['n_sets'] == 1 else 's', d['T'], len(hx) // 2))
        print('%d profile%s in use' % (len(p['profiles']), '' if len(p['profiles']) == 1 else 's'))
    elif cmd == 'label':
        if len(rest) < 2:
            print('label RECORDING REPS [--exercise NAME]')
            return 1
        rec = os.path.splitext(os.path.basename(rest[0]))[0]
        if not os.path.isfile(os.path.join(LIFT, rec + '.bin')):
            rec = os.path.splitext(os.path.basename(find_recording(rec[:3]) or rec))[0]
        try:
            lab = label_set(rec, rest[1], opt('--exercise'), 'sheet.py by hand', background=False)
        except (ValueError, SheetError) as e:
            print('Not done: %s' % e)
            return 1
        print('%s: %s reps, "%s"' % (rec, runs_text(lab), lab['exercise']))
        print(learn_from(rec, manual=True))
    elif cmd == 'reread':
        if not rest:
            print('reread EXERCISE [--since NNN] [--dry-run]')
            return 1
        name = rest[0]
        since = opt('--since')
        recs = [r.get('Recording') for r in live(read_table('Sets')) if ex_key(r.get('Exercise')) == ex_key(name)
                and r.get('Recording') and (since is None or r['Recording'] >= since)]
        if not recs:
            print('No set of "%s" in the sheet.' % name)
            return 0
        if '--dry-run' in rest:
            ok, out = learn_cmd('reread', name)
            print(out)
            print('(dry run: nothing written; %d sets of "%s" in the sheet: %s)' % (len(recs), name, ', '.join(r[:3] for r in recs)))
            return 0
        with Locked():
            for rec in recs:
                print(reread_one(rec, name, 're-read'))
            write_exercises()
    elif cmd == 'exercises':
        rows = exercise_rows()
        nl = netloop_status()
        for r in rows:
            print('%-32s %-9s counted sets %-4s days %-3s count given %d' % (
                r['Exercise'], r['State'] or '-', r['Counted sets'], r['Days'], r['Count given']))
        if not nl['ok']:
            print('(no states: %s)' % nl['why'])
        if '--write' in rest:
            with Locked():
                write_exercises()
            print('(written to the Exercises tab)')
    elif cmd == 'exercises-sync':

        one_at_a_time('exercises-sync', rest, lambda bs: print(
            'Exercises tab: %s' % exercises_sync(force=any('--force' in b for b in bs))))
    elif cmd == 'auto-reread':
        if rest and rest[0] in ('on', 'off'):
            if rest[0] == 'on':
                _save('auto-reread', {'set': time.time()})
            else:
                try:
                    os.remove(_state('auto-reread'))
                except OSError:
                    pass
        print('Re-reading older sets after a manual label: %s' % ('ON' if auto_reread() else
                                                                                   'off (sheet.py reread NAME does it)'))
    elif cmd == 'closed-rows':
        if rest and rest[0] in ('on', 'off'):
            if rest[0] == 'off':
                _save('closed-rows-off', {'set': time.time()})
            else:
                try:
                    os.remove(_state('closed-rows-off'))
                except OSError:
                    pass
        print('Rep rows and speeds from the height closed over the count taken: %s' % (
            'ON' if closed_rows() else 'off (the maths\' rows)'))
    elif cmd == 'sides':
        import today
        if len(rest) >= 2 and rest[-1] in ('on', 'off'):
            name = ' '.join(rest[:-1])
            try:
                st = today.set_sides(name, rest[-1] == 'on')
            except ValueError as e:
                print('Not done: %s' % e)
                return 1
            print('%s: %s' % (st['exercise'], 'one side at a time (a count is a count a side)'
                              if st['one_side_at_a_time'] else 'both sides together'))
            if writer():
                try:
                    with Locked():
                        write_exercises()
                    print('(the Exercises tab written)')
                except SheetError as e:
                    print('The Exercises tab not written: %s' % e)
            print('Sets already in the sheet keep their rows until counted again: recount --dry-run, then --write.')
        elif rest:
            print('sides [EXERCISE on|off]')
            return 1
        else:
            marked = [e.get('name') for e in today.settings()['exercises'].values() if e.get('sides')]
            print('Done one side at a time: %s' % (', '.join(sorted(marked)) if marked else 'none'))
    elif cmd == 'exercise':

        # Exercises tab, as `sides` does)
        import today
        sets_ = {}
        name_parts = []
        for a in rest:
            k, eq, v = a.partition('=')
            if eq and k in ('stick-on', 'concentric', 'starts'):
                sets_[k] = v.strip().replace('-', ' ')
            else:
                name_parts.append(a)
        name = ' '.join(name_parts).strip()
        if not name:
            print('exercise NAME [stick-on=bar|body|weight-stack|handle|moving-part] [concentric=up|down|] [starts=eccentric|'
                  'concentric|movement]')
            return 1
        if sets_:
            st = sets_.get('starts')
            had = False
            if writer() and sets_.get('stick-on'):
                try:                        # a set of it in the sheet: a change of place keeps its day
                    had = any(ex_key(r.get('Exercise')) == ex_key(name) for r in read_table('Sets'))
                except SheetError:
                    pass
            try:
                fx = today.set_facts(name, on=sets_.get('stick-on'), concentric=sets_.get('concentric'),
                                     starts='' if st in ('movement', 'blank') else st, has_sets=had)
                fx = dict(fx, exercise=today.clean_name(name))
            except ValueError as e:
                print('Not done: %s' % e)
                return 1
            if writer():
                try:
                    with Locked():
                        write_exercises()
                    print('(the Exercises tab written)')
                except SheetError as e:
                    print('The Exercises tab not written: %s' % e)
        else:
            fx = dict(today.facts(name), exercise=today.clean_name(name))
        print(facts_words(fx))
    elif cmd == 'rename-columns':
        dry = '--dry-run' in rest
        lines, ok = rename_columns(dry)
        for line in lines:
            print(line)
        return 0 if ok else 1
    elif cmd == 'speeds-from':

        # setting, kept with the Today page's settings; nothing in the sheet changes)
        import today
        if rest:
            try:
                v = today.set_speeds_from(None if rest[0] == 'off' else rest[0])
            except ValueError:
                print('speeds-from [YYYY-MM-DD|off]')
                return 1
        else:
            v = today.speeds_from()
        print('Speeds count from: %s' % (v + ' (the speed figures of earlier sets are left out of the coach\'s history '
                                         'and trends; their weights, reps and e1RM stay)' if v else
                                         'every set (no date set)'))
    elif cmd == 'recount':
        if '--write' not in rest and '--dry-run' not in rest:
            print('recount --dry-run | --write [--only NNN]')
            return 1
        for line in recount('--write' in rest, opt('--only')):
            print(line)
    elif cmd in ('delete', 'restore'):

        if not rest:
            print('%s RECORDING (its full name, or its number)' % cmd)
            return 1
        try:
            rows_ = read_table('Sets') if writer() else []
        except SheetError:
            rows_ = []
        try:
            rec = known_recording(rest[0], rows_)
        except ValueError as e:
            print('Not done: %s.' % e)
            return 1
        if rec is None:
            print('Not done: no recording "%s" on the service, in the queue or in the sheet.' % rest[0])
            return 1
        if cmd == 'delete':
            r = delete_set(rec, BY_TERMINAL)
            wh = r['what']
            print('%s: %s. It was: %s %s, %s, %s lb, %s reps.' % (
                rec, r['line'], wh.get('date') or '?', wh.get('time') or '', wh.get('exercise') or 'no exercise',
                wh.get('weight') if str(wh.get('weight', '')).strip() else '?', wh.get('reps') if
                str(wh.get('reps', '')).strip() else '?'))
            print('Its recording stays on the service. Put it back with: python3 sheet.py restore %s' % rec)
        else:
            r = restore_set(rec, BY_TERMINAL)
            print('%s: %s' % (rec, r['line']))
            if not r['was_deleted']:
                return 1
    elif cmd == 'deleted-sync':
        # (run by itself after a delete or a put-back on the Today page) the sheet's side, then the queue
        def deleted_sync(bs):
            try:
                print(sync_deleted())
            except (SheetError, NotImplementedError) as e:
                print('Not out of the sheet yet: %s' % e)
            out = flush()
            print(out)
            recs = []
            for b in bs:
                if b and b[0] not in recs:
                    recs.append(b[0])
            if recs and 'Sets row' in out:
                for r_ in recs:
                    p_ = recording_path(r_)
                    if p_:
                        take_answer(p_)
                spawn_replay()
        one_at_a_time('deleted-sync', rest[:1], deleted_sync)
    elif cmd in ('stick-plan', 'stick-profiles'):

        # line of JSON, worked out in this environment (testers/front.py runs it in a tester's), and the call noted
        what = cmd.split('-', 1)[1]
        if what == 'plan':
            resume = '--resume=16' in rest
            capacity = MAX_PLAN if resume or '--rows=64' in rest else LEGACY_PLAN
            out = plan_for_stick_asked('--fresh' in rest, capacity=capacity, resume=resume)
        else:
            out = profiles_for_stick()
        note_stick(what, opt('--via') or 'home')
        print(json.dumps(out))
    elif cmd == 'stick-seen' and rest and rest[0] in ('lift', 'plan', 'profiles', 'context', 'note', 'event'):
        note_stick(rest[0], opt('--via') or 'home')
    elif cmd == 'forget':
        with Locked():
            q = [x for x in _load('queue.json', []) if x['name'] != rest[0]]
            _save('queue.json', q)
            sent = _load('sent.json', {})
            for d in sent.values():
                d.pop(rest[0], None)
            _save('sent.json', sent)
        print('Forgotten here: %s (rows already in a sheet stay there)' % rest[0])
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
