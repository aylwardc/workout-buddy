#!/usr/bin/env python3


import copy
import json
import os
import re
import secrets
import struct
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ESP32 = os.path.dirname(os.path.dirname(HERE))


def js_number(x):
    if isinstance(x, int):
        return str(x)
    if x.is_integer() and abs(x) < 1e21:
        return str(int(x))
    r = repr(x)
    m = re.match(r'^(-?[\d.]+)e([+-])0*(\d+)$', r)
    return '%se%s%s' % m.groups() if m else r


def display(v):
    if v is None or v == '':
        return ''
    if isinstance(v, bool):
        return 'TRUE' if v else 'FALSE'
    if isinstance(v, (int, float)):
        return js_number(v)
    s = str(v)
    return s[1:] if s.startswith("'") else s


# what it saw): a value entered as text is read the way Google reads typed input, enough to see a cell change its kind:
# a text that is a plain number becomes that number ("001" -> 1, shown "1"); a leading apostrophe keeps it text. Dates
# and times stay as entered and are told apart by kind_of. kinds(sheet) gives every cell's kind.
NUMBER_LIKE = re.compile(r'^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$')


def entered(v):
    """What Google keeps for a value entered as typed input (typed mode)."""
    if isinstance(v, str) and NUMBER_LIKE.match(v):
        f = float(v)
        return int(f) if f.is_integer() and abs(f) < 1e15 else f
    return v


def kind_of(v):
    """A cell's kind as Google would hold the value: 'blank', 'bool', 'number', 'date', 'time' or 'text'. A value not
    yet entered (a door's stored value) is classed as Google would keep it once typed."""
    if v is None or v == '':
        return 'blank'
    if isinstance(v, bool):
        return 'bool'
    if isinstance(v, (int, float)):
        return 'number'
    s = str(v)
    if s.startswith("'"):
        return 'text'
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
        return 'date'
    if re.fullmatch(r'\d{1,2}:\d{2}(:\d{2})?', s):
        return 'time'
    if NUMBER_LIKE.match(s):
        return 'number'
    return 'text'


def letters(s):
    n = 0
    for ch in s:
        n = n * 26 + ord(ch) - 64
    return n


class Bad(Exception):
    pass


class Book:
    def __init__(self, sid0=0):
        self.tabs = [self.new_tab('Sheet1', sid0)]

    @staticmethod
    def new_tab(title, sid, rows=1000, cols=26):
        return {'title': title, 'sid': sid, 'rows': rows, 'cols': cols, 'fr': 0, 'fc': 0, 'v': [], 'notes': 0,
                'formats': 0}

    def by_title(self, title):
        return next((t for t in self.tabs if t['title'] == title), None)

    def by_sid(self, sid):
        t = next((t for t in self.tabs if t['sid'] == sid), None)
        if t is None:
            raise Bad('No grid with id: %s' % sid)
        return t

    def put(self, t, i, j, v):
        if i > t['rows'] or j > t['cols']:
            raise Bad('Range exceeds grid limits')
        while len(t['v']) < i:
            t['v'].append([])
        r = t['v'][i - 1]
        while len(r) < j:
            r.append('')
        r[j - 1] = '' if v is None else v

    def a1(self, rng):
        """'Title'!A1:B2 (or Title!A1, or 'Title') -> (tab, r0, c0, r1, c1); r1/c1 None = to the grid's end."""
        m = re.fullmatch(r"(?:'((?:[^']|'')*)'|([^!']+))(?:!([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?)?", rng)
        if not m:
            raise Bad('Unable to parse range: %s' % rng)
        title = (m.group(1) or '').replace("''", "'") if m.group(1) is not None else m.group(2)
        t = self.by_title(title)
        if t is None:
            raise Bad('Unable to parse range: %s' % rng)
        if not m.group(3):
            return t, 1, 1, t['rows'], t['cols']
        r0, c0 = int(m.group(4)), letters(m.group(3))
        r1, c1 = (int(m.group(6)), letters(m.group(5))) if m.group(5) else (r0, c0)
        return t, r0, c0, r1, c1

    def shown(self, t, formulas=False):
        out = []
        for r in t['v']:
            line = [(v if formulas and isinstance(v, str) and v.startswith('=') else display(v)) for v in r]
            while line and line[-1] == '':
                line.pop()
            out.append(line)
        while out and not out[-1]:
            out.pop()
        return out

    # ---- spreadsheets:batchUpdate, one request
    def apply(self, rq):
        if len(rq) != 1:
            raise Bad('one kind per request')
        kind, b = next(iter(rq.items()))
        if kind == 'addSheet':
            p = b.get('properties') or {}
            title = p.get('title') or 'Sheet%d' % (len(self.tabs) + 1)
            if any(t['title'].lower() == title.lower() for t in self.tabs):
                raise Bad('A sheet with the name "%s" already exists. Please enter another name.' % title)
            sid = p.get('sheetId')
            if sid is None or any(t['sid'] == sid for t in self.tabs):
                raise Bad('sheetId taken or missing')
            g = p.get('gridProperties') or {}
            t = self.new_tab(title, sid, g.get('rowCount', 1000), g.get('columnCount', 26))
            idx = p.get('index', len(self.tabs))
            if not 0 <= idx <= len(self.tabs):
                raise Bad('index out of range')
            self.tabs.insert(idx, t)
        elif kind == 'deleteSheet':
            t = self.by_sid(b['sheetId'])
            if len(self.tabs) < 2:
                raise Bad("You can't remove all the sheets in a document.")
            self.tabs.remove(t)
        elif kind == 'updateSheetProperties':
            p, fields = b['properties'], b['fields'].split(',')
            t = self.by_sid(p['sheetId'])
            for f in fields:
                if f == 'title':
                    if any(o is not t and o['title'].lower() == p['title'].lower() for o in self.tabs):
                        raise Bad('A sheet with the name "%s" already exists.' % p['title'])
                    t['title'] = p['title']
                elif f == 'index':
                    i = p['index']
                    if not 0 <= i <= len(self.tabs):
                        raise Bad('index out of range')
                    cur = self.tabs.index(t)
                    self.tabs.remove(t)
                    self.tabs.insert(i - 1 if i > cur else i, t)      # Google counts the index before the move
                elif f == 'gridProperties.frozenRowCount':
                    n = p['gridProperties']['frozenRowCount']
                    if n >= t['rows']:
                        raise Bad('You cannot freeze all the rows.')
                    t['fr'] = n
                elif f == 'gridProperties.frozenColumnCount':
                    n = p['gridProperties']['frozenColumnCount']
                    if n >= t['cols']:
                        raise Bad('You cannot freeze all the columns.')
                    t['fc'] = n
                else:
                    raise Bad('field %s not in the pretend' % f)
        elif kind == 'appendDimension':
            t = self.by_sid(b['sheetId'])
            if b['length'] < 1:
                raise Bad('length')
            t['rows' if b['dimension'] == 'ROWS' else 'cols'] += b['length']
        elif kind in ('insertDimension', 'deleteDimension'):
            r = b['range']
            t = self.by_sid(r['sheetId'])
            rows = r['dimension'] == 'ROWS'
            a, z = r['startIndex'], r['endIndex']
            mx, fz = (t['rows'], t['fr']) if rows else (t['cols'], t['fc'])
            if not 0 <= a < z or (kind == 'deleteDimension' and z > mx) or (kind == 'insertDimension' and a > mx):
                raise Bad('Invalid range')
            n = z - a
            if kind == 'deleteDimension':
                unfrozen = max(0, z - max(a, fz))
                if mx - fz - unfrozen < 1:
                    raise Bad('You can\'t delete all the rows on the sheet.')
                if rows:
                    del t['v'][a:z]
                    t['rows'] -= n
                else:
                    for line in t['v']:
                        del line[a:z]
                    t['cols'] -= n
            else:
                if rows:
                    if a < len(t['v']):
                        t['v'][a:a] = [[] for _ in range(n)]
                    t['rows'] += n
                else:
                    for line in t['v']:
                        if a < len(line):
                            line[a:a] = [''] * n
                    t['cols'] += n
        elif kind in ('repeatCell', 'setDataValidation', 'updateCells'):
            r = b['range']
            t = self.by_sid(r['sheetId'])
            if r['endRowIndex'] > t['rows'] or r['endColumnIndex'] > t['cols'] or r['startRowIndex'] < 0 or \
                    r['startColumnIndex'] < 0 or r['startRowIndex'] >= r['endRowIndex'] or \
                    r['startColumnIndex'] >= r['endColumnIndex']:
                raise Bad('Range exceeds grid limits')
            if kind == 'repeatCell' and not b.get('fields'):
                raise Bad('fields is required')
            t['notes' if kind == 'updateCells' else 'formats'] += 1
        elif kind == 'updateDimensionProperties':
            r = b['range']
            t = self.by_sid(r['sheetId'])
            if r['endIndex'] > (t['rows'] if r['dimension'] == 'ROWS' else t['cols']):
                raise Bad('Range exceeds grid limits')
            t['formats'] += 1
        else:
            raise Bad('Invalid request: %s is not in the pretend' % kind)


class FakeGoogle:
    def __init__(self):
        self.books = {}
        self.refresh_ok = {'R'}
        self.codes = {}             # (stage B2) a sign-in code Google would give -> {"sub", "email"} (the connector's sign-in)
        self.access = {}            # access token -> refresh token it came from
        self.calls = []
        self.lock = threading.Lock()
        self.fail_next = None       # (status, message): the next Sheets call answers this
        self.srv = None
        self.base = ''
        self.typed = False

    def add_sheet(self, sheet_id, sid0=0):
        self.books[sheet_id] = Book(sid0)
        return sheet_id

    def shown(self, sheet_id):
        b = self.books[sheet_id]
        return {t['title']: b.shown(t) for t in b.tabs}

    def kinds(self, sheet_id):

        out = {}
        for t in self.books[sheet_id].tabs:
            rows = [[kind_of(v) for v in r] for r in t['v']]
            for r in rows:
                while r and r[-1] == 'blank':
                    r.pop()
            while rows and not rows[-1]:
                rows.pop()
            out[t['title']] = rows
        return out

    def meta(self, sheet_id):
        return {t['title']: {'maxRows': t['rows'], 'maxColumns': t['cols'], 'frozenRows': t['fr'],
                             'frozenColumns': t['fc']} for t in self.books[sheet_id].tabs}

    def count(self, method=None):
        return sum(1 for c in self.calls if c[0] != 'TOKEN' and (method is None or c[0] == method))

    def start(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _j(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def _bad(self, code, msg):
                self._j(code, {'error': {'code': code, 'message': msg, 'status': 'INVALID_ARGUMENT'}})

            def _body(self):
                return self.rfile.read(int(self.headers.get('Content-Length') or 0))

            def _authed(self):
                tok = self.headers.get('Authorization', '')[7:]
                return tok in fake.access

            def do_POST(self):
                raw = self._body()
                u = urllib.parse.urlsplit(self.path)
                if u.path == '/token':
                    f = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
                    with fake.lock:
                        fake.calls.append(('TOKEN', u.path))
                        if f.get('grant_type') == 'authorization_code' and f.get('code') in fake.codes:
                            import base64
                            claims = base64.urlsafe_b64encode(json.dumps(fake.codes[f['code']]).encode()).decode()
                            return self._j(200, {'access_token': 'ya29.' + secrets.token_hex(8), 'scope': 'openid email',
                                                 'id_token': 'x.%s.y' % claims.rstrip('='), 'token_type': 'Bearer'})
                        if f.get('grant_type') != 'refresh_token' or f.get('refresh_token') not in fake.refresh_ok or \
                                not f.get('client_id') or not f.get('client_secret'):
                            return self._j(400, {'error': 'invalid_grant'})
                        tok = 'ya29.' + secrets.token_hex(8)
                        fake.access[tok] = f['refresh_token']
                    return self._j(200, {'access_token': tok, 'expires_in': 3599, 'token_type': 'Bearer'})
                self._sheets('POST', u, raw)

            def do_GET(self):
                self._sheets('GET', urllib.parse.urlsplit(self.path), b'')

            def _sheets(self, method, u, raw):
                m = re.fullmatch(r'/v4/spreadsheets/([^/:]+)(/values:batchGet|/values:batchUpdate|:batchUpdate|)', u.path)
                with fake.lock:
                    fake.calls.append((method, u.path))
                    if not m:
                        return self._bad(404, 'not in the pretend')
                    if not self._authed():
                        return self._bad(401, 'Request had invalid authentication credentials.')
                    if fake.fail_next:
                        st, msg = fake.fail_next
                        fake.fail_next = None
                        return self._bad(st, msg)
                    sheet = urllib.parse.unquote(m.group(1))
                    book = fake.books.get(sheet)
                    if book is None:
                        return self._bad(404, 'Requested entity was not found.')
                    q = urllib.parse.parse_qs(u.query)
                    what = m.group(2)
                    try:
                        if method == 'GET' and what == '' and q.get('includeGridData') == ['true']:
                            # each cell's formula as entered (fields ...userEnteredValue.formulaValue), one range
                            t, r0, c0, r1, c1 = book.a1(q['ranges'][0])
                            rows = []
                            for i in range(r0, r1 + 1):
                                line = t['v'][i - 1] if i <= len(t['v']) else []
                                rows.append({'values': [
                                    ({'userEnteredValue': {'formulaValue': line[j - 1]}}
                                     if j <= len(line) and isinstance(line[j - 1], str) and line[j - 1].startswith('=')
                                     else {}) for j in range(c0, c1 + 1)]})
                            return self._j(200, {'sheets': [{'data': [{'rowData': rows}]}]})
                        if method == 'GET' and what == '':
                            return self._j(200, {'sheets': [{'properties': {
                                'sheetId': t['sid'], 'title': t['title'], 'index': i, 'sheetType': 'GRID',
                                'gridProperties': dict({'rowCount': t['rows'], 'columnCount': t['cols']},
                                                       **({'frozenRowCount': t['fr']} if t['fr'] else {}),
                                                       **({'frozenColumnCount': t['fc']} if t['fc'] else {}))}}
                                for i, t in enumerate(book.tabs)]})
                        if method == 'GET' and what == '/values:batchGet':
                            out = []
                            for rng in q.get('ranges', []):
                                t, r0, c0, r1, c1 = book.a1(rng)
                                vals = book.shown(t, formulas=q.get('valueRenderOption', [''])[0] == 'FORMULA')
                                part = [line[c0 - 1:c1] for line in vals[r0 - 1:r1]]
                                for line in part:
                                    while line and line[-1] == '':
                                        line.pop()
                                while part and not part[-1]:
                                    part.pop()
                                vr = {'range': rng, 'majorDimension': 'ROWS'}
                                if part:
                                    vr['values'] = part
                                out.append(vr)
                            return self._j(200, {'spreadsheetId': sheet, 'valueRanges': out})
                        if method == 'POST' and what == '/values:batchUpdate':
                            body = json.loads(raw)
                            if body.get('valueInputOption') != 'USER_ENTERED':
                                raise Bad('valueInputOption')
                            work = copy.deepcopy(book)
                            for d in body.get('data') or []:
                                t, r0, c0, r1, c1 = work.a1(d['range'])
                                vals = d['values']
                                if len(vals) > r1 - r0 + 1 or any(len(line) > c1 - c0 + 1 for line in vals):
                                    raise Bad('Requested writing within range %s, but tried writing to more' % d['range'])
                                for i, line in enumerate(vals):
                                    for j, v in enumerate(line):
                                        if v is None:
                                            continue
                                        if isinstance(v, (dict, list)):
                                            raise Bad('Invalid value')
                                        work.put(t, r0 + i, c0 + j, entered(v) if fake.typed else v)
                            fake.books[sheet] = work
                            return self._j(200, {'spreadsheetId': sheet})
                        if method == 'POST' and what == ':batchUpdate':
                            work = copy.deepcopy(book)
                            for rq in json.loads(raw).get('requests') or []:
                                work.apply(rq)
                            fake.books[sheet] = work
                            return self._j(200, {'spreadsheetId': sheet, 'replies': []})
                    except Bad as e:
                        return self._bad(400, str(e))
                    except (KeyError, TypeError, ValueError) as e:
                        return self._bad(400, 'Invalid JSON payload (%s)' % type(e).__name__)
                    return self._bad(404, 'not in the pretend')

        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:%d' % self.srv.server_address[1]
        return self

    def stop(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()


# ---------------------------------------------------------------------------------------------- a made-up recording
LIFT_PY = os.environ.get('LIFT_PY') or os.path.join(ESP32, 'lift', '.venv', 'bin', 'python')   # (B3) a worktree: the live one
HEAD_FMT = '<4sHH24sIIIIHHfffHHffbbhIIIB'          # liftfiles' header, up to the flags byte


def madeup_recording(out, exercise='Bench press', weight=100, reps=6, seed=3, set_no=1, sets=3, rom=0.42, start=None, planned=None):
    """A made-up bench press of `reps` reps (lift/replay/madeup.py), made version 4 with the stick's result block and a
    plan label, as test_sheet.py's labelled_copy does; the test flag its maker sets is cleared (a tester's stick sends
    real sets). `start` (stage B2): the epoch second it began, as a stick with the time writes it (default: none, as a
    stick without the time). Written to `out`; returns its bytes."""
    import sys
    sys.path.insert(0, os.path.dirname(HERE))
    import liftfiles
    tmp = out + '.made'
    subprocess.run([LIFT_PY, '-c', 'import sys; from replay import madeup as M; '
                    'M.make(sys.argv[1], M.bench(reps=int(sys.argv[2]), rom=float(sys.argv[3])), seed=int(sys.argv[4]))',
                    tmp, str(reps), str(rom), str(seed)], cwd=os.path.join(ESP32, 'lift'), check=True, capture_output=True)
    data = bytearray(open(tmp, 'rb').read())
    os.remove(tmp)
    h = liftfiles.header(bytes(data))
    data = data[:liftfiles.result_offset(h)]
    struct.pack_into('<H', data, 4, 4)
    if start is not None:
        struct.pack_into('<I', data, 32, int(start))      # the header's start_epoch (liftfiles.FIELDS)
    data[struct.calcsize(HEAD_FMT)] &= 0xFE
    data += struct.pack('<4sHBBBBBBHHHHIB7s', b'LRS1', 32, 1, 0, reps, 0, 20, 0, 500, 450, 100, 480, 300, 1, b'\0' * 7)
    data += struct.pack('<4sHBBBBBBHHII40s', b'LLB1', 64, 1 | 2, 1, set_no, sets, planned or reps, 20, int(weight * 10), 0,
                        1764780000, 0x1234abcd, exercise.encode())
    open(out, 'wb').write(bytes(data))
    return bytes(data)
