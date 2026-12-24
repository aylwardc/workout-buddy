#!/usr/bin/env python3


import fcntl
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MIRRORS = '2026-12-09'          # the VERSION of Code.gs this file follows (test_google_writer.py checks it)
ACTIONS = ['ping', 'ensure', 'read', 'readmany', 'append', 'upsert', 'update', 'replace', 'delete', 'rename', 'ops']
OPS = ['info', 'get', 'set', 'clear', 'insertRows', 'deleteRows', 'insertColumns', 'deleteColumns', 'addTab',
       'renameTab', 'moveTab', 'deleteTab', 'format', 'freeze', 'width', 'dropdown', 'note']
API = 'https://sheets.googleapis.com'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
TIMEOUT = 40
PROPS_S = 600                   # the tabs' properties, as last read or changed here, are used this long (a change a
                                # person made meanwhile is found by Google's refusal, and the call is made again)
NEW_ROWS, NEW_COLS = 1000, 26   # a new tab's grid, as Google makes it

_tokens = {}                    # sha256 of the refresh token -> (access token, good until): memory only
_props = {}                     # sheet id -> (when read, [properties of each tab]), when no file is given
_mem = threading.Lock()


class Refused(Exception):
    """Google did not do it (HTTP status, Google's short reason). Never holds a token."""
    def __init__(self, status, why):
        super().__init__('HTTP %d: %s' % (status, why) if status else why)
        self.status = status


class Failed(Exception):
    """Google itself refuses this step (Code.gs would see an exception from Google): the call answers ok: false."""


# ------------------------------------------------------------------ Google: one sheet, one person's sign-in
class Api:


    def __init__(self, sheet_id, refresh_token=None, client_id=None, client_secret=None, api=None, token_url=None,
                 access_token=None, until=None):
        self.sheet = sheet_id
        self._refresh = refresh_token
        self._client = (client_id, client_secret)
        self._access = access_token
        self._until = until
        self._key = hashlib.sha256(('%s\0%s' % (client_id, refresh_token)).encode()).hexdigest()
        self.api = (api or API).rstrip('/')
        self.token_url = token_url or TOKEN_URL
        self.calls = {'read': 0, 'write': 0}

    ENDED = 'the sign-in this job was given has ended (it lasts an hour): the next try is given a new one'

    def _token(self, fresh=False):
        if self._access is not None:                # (B3) given, never renewed here
            if fresh or (self._until is not None and time.time() >= self._until):
                raise Refused(401, self.ENDED)
            return self._access
        with _mem:
            t = _tokens.get(self._key)
            if t and not fresh and time.time() < t[1]:
                return t[0]
        form = urllib.parse.urlencode({'client_id': self._client[0], 'client_secret': self._client[1],
                                       'refresh_token': self._refresh, 'grant_type': 'refresh_token'}).encode()
        req = urllib.request.Request(self.token_url, data=form, method='POST',
                                     headers={'Content-Type': 'application/x-www-form-urlencoded'})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                out = json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            raise Refused(e.code, 'Google did not renew the sign-in (it may have been taken back)') from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise Refused(0, 'Google\'s sign-in did not answer (%s)' % type(getattr(e, 'reason', e)).__name__) from None
        tok = out.get('access_token') if isinstance(out, dict) else None
        if not tok:
            raise Refused(0, 'Google did not renew the sign-in')
        with _mem:
            _tokens[self._key] = (tok, time.time() + max(60, int(out.get('expires_in') or 3600) - 120))
        return tok

    def call(self, method, path, query=None, body=None):
        url = '%s/v4/spreadsheets/%s%s' % (self.api, urllib.parse.quote(self.sheet, safe=''), path)
        if query:
            url += '?' + urllib.parse.urlencode(query, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        self.calls['write' if method == 'POST' else 'read'] += 1
        for attempt in (0, 1):
            req = urllib.request.Request(url, data=data, method=method,
                                         headers={'Authorization': 'Bearer ' + self._token(fresh=attempt == 1),
                                                  'Content-Type': 'application/json'})
            try:
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    raw = r.read()
                break
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    continue                        # (an access token given from outside: _token refuses plainly)
                why = ''
                try:
                    why = str((json.loads(e.read().decode('utf-8')).get('error') or {}).get('message') or '')
                except (ValueError, AttributeError, OSError):
                    pass
                raise Refused(e.code, re.sub(r'\s+', ' ', why)[:120] or 'refused') from None
            except (urllib.error.URLError, OSError) as e:
                raise Refused(0, 'Google did not answer (%s)' % type(getattr(e, 'reason', e)).__name__) from None
        try:
            return json.loads(raw.decode('utf-8')) if raw else {}
        except ValueError:
            raise Refused(0, 'Google answered something that is not JSON') from None


# ------------------------------------------------------------------ values as the sheet shows them (as Code.gs sees)
class Shown(str):
    """A cell read from Google: its text as shown (getDisplayValues)."""


def js_number(x):
    """A number as JavaScript's String() writes it (Code.gs compares keys this way)."""
    if isinstance(x, int):
        return str(x)
    if x != x:
        return 'NaN'
    if x in (float('inf'), float('-inf')):
        return 'Infinity' if x > 0 else '-Infinity'
    if x.is_integer() and abs(x) < 1e21:
        return str(int(x))
    r = repr(x)
    m = re.match(r'^(-?[\d.]+)e([+-])0*(\d+)$', r)
    return '%se%s%s' % m.groups() if m else r


def shown(v):
    """What a cell holding v shows (as the harness's display(): Google's own for these values)."""
    if isinstance(v, Shown):
        return str(v)
    if v is None or v == '':
        return ''
    if isinstance(v, bool):
        return 'TRUE' if v else 'FALSE'
    if isinstance(v, (int, float)):
        return js_number(v)
    s = str(v)
    return s[1:] if s.startswith("'") else s


def as_shown(v):
    """Code.gs asShown: a value sent in a key or a match, as the sheet would show it."""
    if v is None:
        return ''
    if isinstance(v, bool):
        return 'TRUE' if v else 'FALSE'
    if isinstance(v, (int, float)):
        return js_number(v)
    s = str(v)
    return s[1:] if s.startswith("'") else s


def cell_value(v):
    return '' if v is None else v


def quoted(title):
    return "'%s'" % title.replace("'", "''")


def col_letters(n):
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def col_number(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def whole(n, lo):
    return is_num(n) and float(n).is_integer() and n >= lo


# ------------------------------------------------------------------ the spreadsheet, as Code.gs sees it
class Tab:
    def __init__(self, title, sid, rows=NEW_ROWS, cols=NEW_COLS, frozen_rows=0, frozen_cols=0):
        self.title, self.sid = title, sid
        self.max_r, self.max_c = rows, cols
        self.fr, self.fc = frozen_rows, frozen_cols
        self.rows = []
        self.loaded = False

    def cell(self, i, j):
        r = self.rows[i - 1] if i <= len(self.rows) else None
        return r[j - 1] if r is not None and j <= len(r) else ''

    def put(self, i, j, v):
        while len(self.rows) < i:
            self.rows.append([])
        r = self.rows[i - 1]
        while len(r) < j:
            r.append('')
        r[j - 1] = '' if v is None else v

    def last_row(self):
        for i in range(len(self.rows), 0, -1):
            if any(shown(v) != '' for v in self.rows[i - 1]):
                return i
        return 0

    def last_col(self):
        n = 0
        for r in self.rows:
            for j in range(len(r), n, -1):
                if shown(r[j - 1]) != '':
                    n = j
                    break
        return n

    def grid(self, row, col, nr, nc):
        return [[shown(self.cell(row + i, col + j)) for j in range(nc)] for i in range(nr)]


class Book:
    """The spreadsheet for one call: the tabs as read, Code.gs's steps applied to them, and the changes to send."""

    def __init__(self, api, props_path=None):
        self.api = api
        self.props_path = props_path   # the tabs' properties kept for every program writing this sheet (no secret)
        self.props_dirty = False
        self.tabs = []
        self.struct = []            # spreadsheets:batchUpdate requests waiting
        self.cells = {}             # sheet id -> {(row, col): value} waiting
        self.titles = {}            # sheet id -> its title when its cells were changed
        self.sent = False           # something was sent to Google in this call
        self._props(False)

    # ---- reading
    def _kept(self):
        if self.props_path:
            try:
                with open(self.props_path) as f:
                    d = json.load(f)
                if d.get('sheet') == self.api.sheet:
                    return d['at'], d['tabs']
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
            return None
        with _mem:
            return _props.get(self.api.sheet)

    def _keep(self, p):
        if not self.props_path:
            with _mem:
                _props[self.api.sheet] = p
            return
        tmp = self.props_path + '.tmp'
        old = os.umask(0o077)
        try:
            with open(tmp, 'w') as f:
                json.dump({'sheet': self.api.sheet, 'at': p[0], 'tabs': p[1]}, f)
            os.replace(tmp, self.props_path)
        except OSError:
            pass
        finally:
            os.umask(old)

    def _props(self, fresh):
        p = None if fresh else self._kept()
        if not p or not 0 <= time.time() - p[0] <= PROPS_S:
            out = self.api.call('GET', '', {'fields': 'sheets.properties'})
            p = (time.time(), [s.get('properties') or {} for s in out.get('sheets') or []])
            self.props_dirty = True
        self.tabs = []
        for pr in sorted(p[1], key=lambda x: x.get('index', 0)):
            g = pr.get('gridProperties') or {}
            self.tabs.append(Tab(pr.get('title', ''), pr.get('sheetId', 0), g.get('rowCount', 0), g.get('columnCount', 0),
                                 g.get('frozenRowCount', 0), g.get('frozenColumnCount', 0)))

    def remember(self):
        """The tabs' properties as they are now (read, or after a change of ours), for the next call."""
        if not self.props_dirty:
            return
        self.props_dirty = False
        self._keep((time.time(), [
                {'sheetId': t.sid, 'title': t.title, 'index': i,
                 'gridProperties': {'rowCount': t.max_r, 'columnCount': t.max_c, 'frozenRowCount': t.fr,
                                    'frozenColumnCount': t.fc}} for i, t in enumerate(self.tabs)]))

    def load(self, names=None):
        """The values of these tabs (every tab with None), as shown, in one read."""
        want = [t for t in self.tabs if not t.loaded and (names is None or t.title in names)]
        if not want:
            return
        out = self.api.call('GET', '/values:batchGet', {'ranges': [quoted(t.title) for t in want],
                                                        'majorDimension': 'ROWS',
                                                        'valueRenderOption': 'FORMATTED_VALUE'})
        vr = out.get('valueRanges') or []
        for t, r in zip(want, vr):
            t.rows = [[Shown(str(v)) for v in row] for row in (r.get('values') or [])]
            t.loaded = True
        for t in want[len(vr):]:
            t.loaded = True

    def by_name(self, name):
        return next((t for t in self.tabs if t.title == name), None)

    # ---- changes
    def request(self, req, moves=None):
        """A change of tabs, grid or format. moves: the sheet id whose cells it moves or names (renamed, deleted, rows
        or columns inserted or deleted): cells changed on that tab before it are sent first."""
        if moves is not None and self.cells.get(moves):
            self.flush()
        self.struct.append(req)

    def set_cell(self, t, i, j, v):
        t.put(i, j, v)
        self.cells.setdefault(t.sid, {})[(i, j)] = cell_value(v)
        self.titles[t.sid] = t.title

    def flush(self):
        # (a call Google refuses changes nothing: `sent` is set only by one it did)
        if self.struct:
            self.props_dirty = True
            reqs, self.struct = self.struct, []
            self.api.call('POST', ':batchUpdate', body={'requests': reqs})
            self.sent = True
        if self.cells:
            data = []
            for sid, cells in self.cells.items():
                data += value_ranges(self.titles[sid], cells)
            self.cells = {}
            if data:
                self.api.call('POST', '/values:batchUpdate', body={'valueInputOption': 'USER_ENTERED', 'data': data})
                self.sent = True
        self.remember()

    def new_sid(self):
        used = {t.sid for t in self.tabs}
        n = int(hashlib.sha256(('%s%d' % (time.time(), len(used))).encode()).hexdigest()[:7], 16) + 1
        while n in used:
            n += 1
        return n

    # ---- Google's own objects, as Code.gs uses them
    def insert_sheet(self, name, index):
        t = Tab(name, self.new_sid())
        t.loaded = True
        self.request({'addSheet': {'properties': {'sheetId': t.sid, 'title': name, 'index': index,
                                                  'gridProperties': {'rowCount': NEW_ROWS, 'columnCount': NEW_COLS}}}})
        self.tabs.insert(index, t)
        return t

    def delete_sheet(self, t):
        if len(self.tabs) < 2:
            raise Failed('a spreadsheet keeps one tab at least')
        self.request({'deleteSheet': {'sheetId': t.sid}}, moves=t.sid)
        self.tabs.remove(t)

    def fit(self, t, rows, cols):
        if rows > t.max_r:
            self.request({'appendDimension': {'sheetId': t.sid, 'dimension': 'ROWS', 'length': rows - t.max_r}})
            t.max_r = rows
        if cols > t.max_c:
            self.request({'appendDimension': {'sheetId': t.sid, 'dimension': 'COLUMNS', 'length': cols - t.max_c}})
            t.max_c = cols

    def check_range(self, t, row, col, nr, nc):
        if nr < 1 or nc < 1 or row < 1 or col < 1 or row + nr - 1 > t.max_r or col + nc - 1 > t.max_c:
            raise Failed('The coordinates of the range are outside the dimensions of the sheet.')

    def grid_range(self, t, row, col, nr, nc):
        return {'sheetId': t.sid, 'startRowIndex': row - 1, 'endRowIndex': row - 1 + nr, 'startColumnIndex': col - 1,
                'endColumnIndex': col - 1 + nc}

    def bold(self, t, row, col, nr, nc, on=True):
        self.check_range(t, row, col, nr, nc)
        self.request({'repeatCell': {'range': self.grid_range(t, row, col, nr, nc),
                                     'cell': {'userEnteredFormat': {'textFormat': {'bold': bool(on)}}},
                                     'fields': 'userEnteredFormat.textFormat.bold'}})

    def freeze(self, t, rows=None, cols=None):
        g, f = {}, []
        if rows is not None:
            if rows >= t.max_r:
                raise Failed('cannot freeze every row')
            g['frozenRowCount'], t.fr = rows, rows
            f.append('gridProperties.frozenRowCount')
        if cols is not None:
            if cols >= t.max_c:
                raise Failed('cannot freeze every column')
            g['frozenColumnCount'], t.fc = cols, cols
            f.append('gridProperties.frozenColumnCount')
        self.request({'updateSheetProperties': {'properties': {'sheetId': t.sid, 'gridProperties': g},
                                                'fields': ','.join(f)}})

    def set_values(self, t, row, col, values):
        self.check_range(t, row, col, len(values), len(values[0]) if values else 0)
        for i, r in enumerate(values):
            for j, v in enumerate(r):
                self.set_cell(t, row + i, col + j, v)

    def clear_content(self, t, row, col, nr, nc):
        self.check_range(t, row, col, nr, nc)
        for i in range(row, row + nr):
            for j in range(col, col + nc):
                if shown(t.cell(i, j)) != '':
                    self.set_cell(t, i, j, '')

    def delete_dimension(self, t, rows, at, count):
        """deleteRow(s) / deleteColumns, with Google's own refusal."""
        mx, fz = (t.max_r, t.fr) if rows else (t.max_c, t.fc)
        if at < 1 or count < 1 or at + count - 1 > mx:
            raise Failed('Those rows are out of bounds.')
        unfrozen = max(0, at + count - 1 - max(at - 1, fz))
        if mx - fz - unfrozen < 1:
            raise Failed('Sorry, it is not possible to delete all non-frozen %ss.' % ('row' if rows else 'column'))
        self.request({'deleteDimension': {'range': {'sheetId': t.sid, 'dimension': 'ROWS' if rows else 'COLUMNS',
                                                    'startIndex': at - 1, 'endIndex': at - 1 + count}}}, moves=t.sid)
        if rows:
            del t.rows[at - 1:at - 1 + count]
            t.max_r -= count
        else:
            for r in t.rows:
                del r[at - 1:at - 1 + count]
            t.max_c -= count

    def insert_dimension(self, t, rows, at, count):
        """insertRowsBefore / insertColumnsBefore."""
        self.request({'insertDimension': {'range': {'sheetId': t.sid, 'dimension': 'ROWS' if rows else 'COLUMNS',
                                                    'startIndex': at - 1, 'endIndex': at - 1 + count},
                                          'inheritFromBefore': False}}, moves=t.sid)
        if rows:
            if at - 1 < len(t.rows):
                t.rows[at - 1:at - 1] = [[] for _ in range(count)]
            t.max_r += count
        else:
            for r in t.rows:
                if at - 1 < len(r):
                    r[at - 1:at - 1] = [''] * count
            t.max_c += count


def forget_props(sheet, props_path=None):
    """The tabs' properties kept are dropped: the next call reads them from Google."""
    if props_path:
        try:
            os.remove(props_path)
        except OSError:
            pass
    with _mem:
        _props.pop(sheet, None)


def value_ranges(title, cells):
    """{(row, col): value} -> as few rectangles as rows and runs of columns allow, for values:batchUpdate."""
    by_row = {}
    for (i, j), v in cells.items():
        by_row.setdefault(i, {})[j] = v
    rects = []                       # [row0, row1, col0, col1, values]
    for i in sorted(by_row):
        cols = sorted(by_row[i])
        runs, start = [], cols[0]
        for a, b in zip(cols, cols[1:] + [None]):
            if b != a + 1:
                runs.append((start, a))
                start = b
        for c0, c1 in runs:
            line = [by_row[i][j] for j in range(c0, c1 + 1)]
            last = rects[-1] if rects else None
            if last and last[1] == i - 1 and last[2] == c0 and last[3] == c1:
                last[1] = i
                last[4].append(line)
            else:
                rects.append([i, i, c0, c1, [line]])
    return [{'range': '%s!%s%d:%s%d' % (quoted(title), col_letters(c0), r0, col_letters(c1), r1), 'majorDimension': 'ROWS',
             'values': vals} for r0, r1, c0, c1, vals in rects]


# ------------------------------------------------------------------ Code.gs, its actions
def headers_of(t):
    n = t.last_col()
    if n < 1 or t.last_row() < 1:
        return []
    return t.grid(1, 1, 1, n)[0]


def a_ensure(b, q):
    b.load([q.get('table'), q.get('dropEmpty')])
    sh = b.by_name(q.get('table'))
    made = False
    if not sh:
        sh = b.insert_sheet(q.get('table'), len(b.tabs))
        made = True
    have = headers_of(sh)
    added = []
    for h in q.get('headers') or []:
        if h not in have:
            have.append(h)
            added.append(h)
            b.fit(sh, 1, len(have))
            b.set_cell(sh, 1, len(have), h)
    if have and (made or added or sh.fr != 1):       # (here only when something changed: see the top)
        b.bold(sh, 1, 1, 1, len(have))
        b.freeze(sh, rows=1)
    if q.get('dropEmpty'):
        old = b.by_name(q['dropEmpty'])
        if old and old.last_row() == 0 and len(b.tabs) > 1:
            b.delete_sheet(old)
    return {'ok': True, 'made': made, 'added': added, 'headers': have}


def a_read(b, q):
    b.load([q.get('table')])
    sh = b.by_name(q.get('table'))
    if not sh:
        return {'ok': False, 'error': 'no such tab', 'table': q.get('table')}
    if sh.last_row() < 1:
        return {'ok': True, 'headers': [], 'rows': []}
    v = sh.grid(1, 1, max(1, sh.last_row()), max(1, sh.last_col()))
    return {'ok': True, 'headers': v[0], 'rows': v[1:]}


def _add_headers(b, sh, have, rows):
    for r in rows:
        for h in r:
            if h not in have:
                have.append(h)
                b.fit(sh, 1, len(have))
                b.set_cell(sh, 1, len(have), h)
                b.bold(sh, 1, len(have), 1, 1)


def a_write(b, q, update):
    b.load([q.get('table')])
    sh = b.by_name(q.get('table'))
    if not sh:
        return {'ok': False, 'error': 'no such tab', 'table': q.get('table')}
    have = headers_of(sh)
    rows = q.get('rows') or []
    _add_headers(b, sh, have, rows)
    key = q.get('key') or []
    key_cols = [have.index(h) if h in have else -1 for h in key]
    last = sh.last_row()
    seen = {}
    if last > 1 and key:
        b.check_range(sh, 2, 1, last - 1, len(have))
        for i, row in enumerate(sh.grid(2, 1, last - 1, len(have))):
            seen['\u0001'.join(row[c] if c >= 0 else '' for c in key_cols)] = i + 2
    blank_only = q.get('onlyIfBlank') or []
    added = updated = skipped = 0
    fresh = []
    for r in rows:
        k = '\u0001'.join(as_shown(r.get(h)) for h in key)
        at = seen.get(k, 0) if key else 0
        if at < 0:
            skipped += 1
            continue
        if at:
            if not update:
                skipped += 1
                continue
            for h in r:
                c = have.index(h) + 1
                if h in blank_only and shown(sh.cell(at, c)) != '':
                    continue
                b.set_cell(sh, at, c, cell_value(r[h]))
            updated += 1
            continue
        fresh.append([cell_value(r.get(h)) for h in have])
        if key:
            seen[k] = -1
        added += 1
    if fresh:
        at0 = sh.last_row() + 1
        b.fit(sh, at0 + len(fresh) - 1, len(have))
        b.set_values(sh, at0, 1, fresh)
    return {'ok': True, 'added': added, 'updated': updated, 'skipped': skipped}


def _matches(row, have, match, mk):
    return all(row[have.index(h)] == as_shown(match[h]) for h in mk)


def a_update(b, q):
    b.load([q.get('table')])
    sh = b.by_name(q.get('table'))
    if not sh:
        return {'ok': False, 'error': 'no such tab', 'table': q.get('table')}
    have = headers_of(sh)
    match, sets = q.get('match') or {}, q.get('set') or {}
    mk, sk = list(match), list(sets)
    if not mk or not sk:
        return {'ok': False, 'error': 'match and set are both needed'}
    missing = [h for h in mk + sk if h not in have]
    if missing:
        return {'ok': False, 'error': 'no such column', 'columns': missing}
    last, n = sh.last_row(), 0
    if last > 1:
        for i, row in enumerate(sh.grid(2, 1, last - 1, len(have))):
            if not _matches(row, have, match, mk):
                continue
            for h in sk:
                b.set_cell(sh, i + 2, have.index(h) + 1, cell_value(sets[h]))
            n += 1
    return {'ok': True, 'updated': n}


def a_delete(b, q):
    b.load([q.get('table')])
    sh = b.by_name(q.get('table'))
    if not sh:
        return {'ok': False, 'error': 'no such tab', 'table': q.get('table')}
    have = headers_of(sh)
    match = q.get('match') or {}
    mk = list(match)
    if len(mk) < 2:
        return {'ok': False, 'error': 'match needs two columns at least'}
    missing = [h for h in mk if h not in have]
    if missing:
        return {'ok': False, 'error': 'no such column', 'columns': missing}
    last, n = sh.last_row(), 0
    if last > 1:
        body = sh.grid(2, 1, last - 1, len(have))
        for i in range(len(body) - 1, -1, -1):
            if _matches(body[i], have, match, mk):
                b.delete_dimension(sh, True, i + 2, 1)
                n += 1
    return {'ok': True, 'deleted': n}


def a_replace(b, q):
    b.load([q.get('table')])
    sh = b.by_name(q.get('table'))
    if not sh:
        return {'ok': False, 'error': 'no such tab', 'table': q.get('table')}
    have = headers_of(sh)
    rows = q.get('rows') or []
    _add_headers(b, sh, have, rows)
    if not have:
        return {'ok': False, 'error': 'the tab has no header row'}
    last = sh.last_row()
    if last > 1:
        b.clear_content(sh, 2, 1, last - 1, sh.last_col())
    if rows:
        b.fit(sh, len(rows) + 1, len(have))
        b.set_values(sh, 2, 1, [[cell_value(r.get(h)) for h in have] for r in rows])
    return {'ok': True, 'rows': len(rows)}


def a_rename(b, q):
    b.load([q.get('table')])
    sh = b.by_name(q.get('table'))
    if not sh:
        return {'ok': False, 'error': 'no such tab', 'table': q.get('table')}
    have = headers_of(sh)
    i = have.index(q['from']) if q.get('from') in have else -1
    j = have.index(q['to']) if q.get('to') in have else -1
    if j >= 0 and i < 0:
        return {'ok': True, 'renamed': False, 'why': 'already renamed'}
    if i < 0:
        return {'ok': True, 'renamed': False, 'why': 'no such column'}
    if j >= 0:
        return {'ok': True, 'renamed': False, 'why': 'both names are there'}
    b.set_cell(sh, 1, i + 1, q['to'])
    return {'ok': True, 'renamed': True}


def a_readmany(b, q):
    tables = q.get('tables') or []
    b.load(list(tables))
    return {'ok': True, 'tabs': {t: a_read(b, {'table': t}) for t in tables}}


# ---- ops
def a_ops(b, q):
    lst, results = q.get('ops'), []
    if not isinstance(lst, list):
        return {'ok': False, 'done': 0, 'error': 'ops must be a list', 'results': results}
    names = set()
    for o in lst:
        if isinstance(o, dict):
            if o.get('op') == 'info':
                names = None
                break
            for k in ('table', 'to'):
                if isinstance(o.get(k), str):
                    names.add(o[k])
    b.load(None if names is None else list(names))
    for i, o in enumerate(lst):
        o = o if isinstance(o, dict) else {}
        try:
            r = 'unknown operation' if o.get('op') not in OPS else run_op(b, o)
        except Failed as e:
            r = str(e)
        if isinstance(r, str):
            return {'ok': False, 'done': i, 'error': 'op %d (%s): %s' % (i + 1, _js(o.get('op')), r), 'results': results}
        results.append(r)
    return {'ok': True, 'results': results}


def _js(v):
    """A value as JavaScript's string concatenation writes it (the error's op name)."""
    if v is None:
        return 'undefined'
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if is_num(v):
        return js_number(v)
    return str(v) if isinstance(v, str) else '[object Object]'


def taken(b, name):
    return any(t.title.lower() == name.lower() for t in b.tabs)


def block(s):
    m = re.match(r'^([A-Z]{1,3})([1-9][0-9]{0,6})(?::([A-Z]{1,3})([1-9][0-9]{0,6}))?$', s) if isinstance(s, str) else None
    if not m:
        return 'a1 must be a cell like B2 or a block like B2:D9'
    c1, r1 = col_number(m.group(1)), int(m.group(2))
    c2, r2 = (col_number(m.group(3)), int(m.group(4))) if m.group(3) else (c1, r1)
    return {'row': min(r1, r2), 'column': min(c1, c2), 'rows': abs(r2 - r1) + 1, 'columns': abs(c2 - c1) + 1}


def range_of(sh, a1):
    bl = block(a1)
    if isinstance(bl, str):
        return bl
    if bl['row'] + bl['rows'] - 1 > sh.max_r or bl['column'] + bl['columns'] - 1 > sh.max_c:
        return 'a1 is outside the tab (%d rows, %d columns)' % (sh.max_r, sh.max_c)
    return bl


def deletable(at, count, mx, frozen):
    if not whole(at, 1) or not whole(count, 1) or at + count - 1 > mx:
        return 'they must be inside the tab (%d)' % mx
    unfrozen = at + count - 1 - max(at - 1, frozen)
    if mx - frozen - max(unfrozen, 0) < 1:
        return 'that would delete every row or column that is not frozen'
    return ''


def _hex(c):
    m = re.fullmatch(r'#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})', c or '')
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = ''.join(x * 2 for x in h)
    return {'red': int(h[0:2], 16) / 255, 'green': int(h[2:4], 16) / 255, 'blue': int(h[4:6], 16) / 255}


def _number_type(pattern):
    p = re.sub(r'"[^"]*"|\\.', '', pattern)
    if p.strip() == '@':
        return 'TEXT'
    if re.search(r'[yYdDhHsS]|\bm{3,}\b|AM/PM', p):
        return 'DATE_TIME'
    return 'NUMBER'


def run_op(b, o):
    n = len(b.tabs)
    op = o.get('op')
    if op == 'info':
        return {'tabs': [{'name': t.title, 'lastRow': t.last_row(), 'lastColumn': t.last_col(), 'gridRows': t.max_r,
                          'gridColumns': t.max_c, 'frozenRows': t.fr, 'frozenColumns': t.fc} for t in b.tabs]}
    table = o.get('table')
    if not isinstance(table, str) or not table:
        return 'table is needed'
    if op == 'addTab':
        if taken(b, table):
            return 'a tab with that name is there already'
        if 'index' in o and not (whole(o['index'], 1) and o['index'] <= n + 1):
            return 'index must be 1 to %d' % (n + 1)
        b.insert_sheet(table, n if 'index' not in o else int(o['index']) - 1)
        return {}
    sh = b.by_name(table)
    if not sh:
        return 'no such tab'
    max_r, max_c = sh.max_r, sh.max_c
    if op == 'renameTab':
        to = o.get('to')
        if not isinstance(to, str) or not to:
            return 'to is needed'
        if taken(b, to):
            return 'a tab with that name is there already'
        b.request({'updateSheetProperties': {'properties': {'sheetId': sh.sid, 'title': to}, 'fields': 'title'}},
                  moves=sh.sid)
        sh.title = to
        sh.loaded = True
        return {}
    if op == 'moveTab':
        if not (whole(o.get('index'), 1) and o['index'] <= n):
            return 'index must be 1 to %d' % n
        cur, to = b.tabs.index(sh), int(o['index']) - 1
        # Google counts the new index before the move: a tab moved to the right goes before the tab after its place
        b.request({'updateSheetProperties': {'properties': {'sheetId': sh.sid, 'index': to + 1 if to > cur else to},
                                             'fields': 'index'}})
        b.tabs.remove(sh)
        b.tabs.insert(to, sh)
        return {}
    if op == 'deleteTab':
        if o.get('confirm') != table:
            return 'confirm must be the tab\'s name'
        if n < 2:
            return 'the last tab is never deleted'
        b.delete_sheet(sh)
        return {}
    if op in ('insertRows', 'insertColumns', 'deleteRows', 'deleteColumns'):
        rows = 'Rows' in op
        at, mx = (o.get('row'), max_r) if rows else (o.get('column'), max_c)
        what = 'row' if rows else 'column'
        if op.startswith('delete'):
            why = deletable(at, o.get('count'), mx, sh.fr if rows else sh.fc)
            if why:
                return what + ' and count: ' + why
            b.delete_dimension(sh, rows, int(at), int(o['count']))
            return {}
        if not whole(at, 1) or at > mx:
            return '%s must be 1 to %d' % (what, mx)
        if not whole(o.get('count'), 1):
            return 'count must be 1 or more'
        b.insert_dimension(sh, rows, int(at), int(o['count']))
        return {}
    if op == 'freeze':
        if 'rows' not in o and 'columns' not in o:
            return 'rows or columns is needed'
        if 'rows' in o and not (whole(o['rows'], 0) and o['rows'] < max_r):
            return 'rows must be 0 to %d' % (max_r - 1)
        if 'columns' in o and not (whole(o['columns'], 0) and o['columns'] < max_c):
            return 'columns must be 0 to %d' % (max_c - 1)
        b.freeze(sh, int(o['rows']) if 'rows' in o else None, int(o['columns']) if 'columns' in o else None)
        return {}
    if op == 'width':
        if not (whole(o.get('column'), 1) and o['column'] <= max_c):
            return 'column must be 1 to %d' % max_c
        if not whole(o.get('px'), 1):
            return 'px must be 1 or more'
        c = int(o['column'])
        b.request({'updateDimensionProperties': {'range': {'sheetId': sh.sid, 'dimension': 'COLUMNS',
                                                           'startIndex': c - 1, 'endIndex': c},
                                                 'properties': {'pixelSize': int(o['px'])}, 'fields': 'pixelSize'}})
        return {}
    if op == 'get':
        if 'a1' not in o:
            if sh.last_row() < 1 or sh.last_col() < 1:
                return {'values': []}
            rg = {'row': 1, 'column': 1, 'rows': sh.last_row(), 'columns': sh.last_col()}
        else:
            rg = range_of(sh, o['a1'])
            if isinstance(rg, str):
                return rg
        if o.get('formulas') is True:
            return {'values': formulas(b, sh, rg)}
        return {'values': sh.grid(rg['row'], rg['column'], rg['rows'], rg['columns'])}
    if op == 'set':
        bl, v = block(o.get('a1')), o.get('values')
        if isinstance(bl, str):
            return bl
        if not isinstance(v, list) or not v:
            return 'values must be a list of rows'
        for r in v:
            if not isinstance(r, list) or not r or len(r) != len(v[0]):
                return 'values must be rows of the same length, 1 or more'
            for x in r:
                if not (x is None or isinstance(x, (str, bool)) or is_num(x)):
                    return 'a value must be text, a number, true or false'
        b.fit(sh, bl['row'] + len(v) - 1, bl['column'] + len(v[0]) - 1)
        b.set_values(sh, bl['row'], bl['column'], [[cell_value(x) for x in r] for r in v])
        return {'rows': len(v), 'columns': len(v[0])}
    rg = range_of(sh, o.get('a1'))
    if isinstance(rg, str):
        return rg
    gr = b.grid_range(sh, rg['row'], rg['column'], rg['rows'], rg['columns'])
    if op == 'clear':
        b.clear_content(sh, rg['row'], rg['column'], rg['rows'], rg['columns'])
        return {}
    if op == 'format':
        aligns = ['left', 'center', 'right', 'normal']
        if 'bold' in o and not isinstance(o['bold'], bool):
            return 'bold must be true or false'
        if 'wrap' in o and not isinstance(o['wrap'], bool):
            return 'wrap must be true or false'
        if 'numberFormat' in o and not isinstance(o['numberFormat'], str):
            return 'numberFormat must be text'
        if 'background' in o and o['background'] is not None and not isinstance(o['background'], str):
            return 'background must be a colour like #ffffff, or null'
        if 'align' in o and o['align'] not in aligns:
            return 'align must be one of ' + ', '.join(aligns)
        fmt, fields = {}, []
        if 'bold' in o:
            fmt['textFormat'] = {'bold': o['bold']}
            fields.append('userEnteredFormat.textFormat.bold')
        if 'wrap' in o:
            fmt['wrapStrategy'] = 'WRAP' if o['wrap'] else 'OVERFLOW_CELL'
            fields.append('userEnteredFormat.wrapStrategy')
        if 'numberFormat' in o:
            fmt['numberFormat'] = {'type': _number_type(o['numberFormat']), 'pattern': o['numberFormat']}
            fields.append('userEnteredFormat.numberFormat')
        if 'background' in o:
            if o['background'] is not None:
                c = _hex(o['background'])
                if c is None:
                    return 'background must be a colour like #ffffff, or null'
                fmt['backgroundColor'] = c
            fields.append('userEnteredFormat.backgroundColor')
        if 'align' in o:
            if o['align'] != 'normal':
                fmt['horizontalAlignment'] = o['align'].upper()
            fields.append('userEnteredFormat.horizontalAlignment')
        if not fields:
            return 'bold, wrap, numberFormat, background or align is needed'
        b.request({'repeatCell': {'range': gr, 'cell': {'userEnteredFormat': fmt}, 'fields': ','.join(fields)}})
        return {}
    if op == 'dropdown':
        vs = o.get('values', 'missing')
        if vs is not None and (not isinstance(vs, list) or not vs):
            return 'values must be a list (or null to remove it)'
        if vs and any(not (isinstance(x, str) or is_num(x)) for x in vs):
            return 'values must be text or numbers'
        req = {'range': gr}
        if vs:
            req['rule'] = {'condition': {'type': 'ONE_OF_LIST',
                                         'values': [{'userEnteredValue': x if isinstance(x, str) else js_number(x)}
                                                    for x in vs]},
                           'showCustomUi': True, 'strict': False}
        b.request({'setDataValidation': req})
        return {}
    # note
    text = o.get('text')
    if not isinstance(text, str):
        return 'text is needed (\'\' removes the note)'
    b.request({'updateCells': {'range': gr, 'fields': 'note',
                               'rows': [{'values': [({'note': text} if text else {}) for _ in range(rg['columns'])]}
                                        for _ in range(rg['rows'])]}})
    return {}


def formulas(b, sh, rg):
    """getFormulas over a range: what was changed so far is sent first, then each cell's formula as entered ('' for a
    cell that holds none: a text typed with a leading apostrophe is not a formula, as for the script)."""
    b.flush()
    a1 = '%s!%s%d:%s%d' % (quoted(sh.title), col_letters(rg['column']), rg['row'],
                           col_letters(rg['column'] + rg['columns'] - 1), rg['row'] + rg['rows'] - 1)
    out = b.api.call('GET', '', {'ranges': [a1], 'includeGridData': 'true',
                                 'fields': 'sheets.data.rowData.values.userEnteredValue.formulaValue'})
    data = (((out.get('sheets') or [{}])[0].get('data') or [{}])[0].get('rowData')) or []
    res = []
    for i in range(rg['rows']):
        line = (data[i].get('values') if i < len(data) and isinstance(data[i], dict) else None) or []
        res.append([str(((line[j] or {}).get('userEnteredValue') or {}).get('formulaValue') or '') if j < len(line) else ''
                    for j in range(rg['columns'])])
    return res


def a_ping(b, q):
    return {'ok': True, 'tabs': [t.title for t in b.tabs], 'version': MIRRORS, 'actions': list(ACTIONS), 'ops': list(OPS)}


HANDLERS = {'ping': a_ping, 'ensure': a_ensure, 'read': a_read, 'append': lambda b, q: a_write(b, q, False),
            'upsert': lambda b, q: a_write(b, q, True), 'update': a_update, 'replace': a_replace, 'delete': a_delete,
            'rename': a_rename, 'readmany': a_readmany, 'ops': a_ops}


class Door:
    """Code.gs's doPost for one sheet: `answer(q)` takes the JSON object the script would be sent and gives its answer.
    Raises Refused when Google does not answer or refuses (sheet.py: SheetError, the set waits in the queue)."""

    def __init__(self, api, lock_path=None, props_path=None):
        self.api = api
        self.lock_path = lock_path
        self.props_path = props_path

    def answer(self, q):
        if not isinstance(q, dict):
            return {'ok': False, 'error': 'unknown action'}
        fn = HANDLERS.get(q.get('action'))
        if fn is None:
            return {'ok': False, 'error': 'unknown action'}
        lockf = None
        if self.lock_path:                     # the script's lock (LockService): one call at a time on this sheet
            os.makedirs(os.path.dirname(self.lock_path), mode=0o700, exist_ok=True)
            lockf = open(self.lock_path, 'a')
            t0 = time.time()
            while True:
                try:
                    fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.time() - t0 > 20:
                        lockf.close()
                        raise Refused(0, 'another call held the sheet for 20 seconds')
                    time.sleep(0.05)
        try:
            for attempt in (0, 1):
                b = None
                try:
                    b = Book(self.api, self.props_path)
                    out = fn(b, q)
                    b.flush()
                    return out
                except Failed as e:            # Google refused a step: what was done before it stays done
                    b.flush()
                    return {'ok': False, 'error': 'Exception: %s' % e}
                except Refused as e:
                    # tabs or grid changed by a person since they were read: read them again, once, if nothing of this
                    # call was sent yet
                    if attempt == 0 and e.status == 400 and not (b and b.sent):
                        forget_props(self.api.sheet, self.props_path)
                        continue
                    raise
                except (KeyError, ValueError, TypeError, IndexError, AttributeError) as e:
                    return {'ok': False, 'error': 'Exception: %s' % type(e).__name__}
        finally:
            if lockf:
                fcntl.flock(lockf, fcntl.LOCK_UN)
                lockf.close()
