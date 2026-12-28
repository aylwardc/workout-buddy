#!/usr/bin/env python3
'Render one authenticated page job or refresh its profile.'


import base64
import datetime
import html
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heights_page  # noqa: E402
import today  # noqa: E402
import today_page  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ESP32 = os.path.dirname(HERE)
REPLAYS = os.environ.get('LIFT_REPLAYS', os.path.join(ESP32, 'lift', 'replays'))
REC_RE = re.compile(r'^/replay/([0-9]{1,5}(?:-[0-9]{8}-[0-9]{4})?(?:-[a-z0-9]{1,8})?)\.html$')
# the pages carry their own scripts and styles inline and need nothing from anywhere else
CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; " \
      "form-action 'none'; frame-ancestors 'none'"
# the Today page also talks to this server (its JSON and its three writes), and to nothing else
CSP_TODAY = CSP + "; connect-src 'self'"
MAX_POST = 4096
DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
PLAN_STALE_S = 15 * 60          # a page opened when the plan copy is older than this asks for a fresh read (background)
PLAN_ASK_EVERY_S = 5 * 60       # ... at most this often
_plan_asked = {'at': 0.0}
_write_lock = threading.Lock()


def maybe_refresh_plan():

    try:
        import sheet
        raw = sheet._load('plan.json', None) or {}
        now = time.time()
        if now - (raw.get('read') or 0) > PLAN_STALE_S and now - _asked_at('plan', _plan_asked) > PLAN_ASK_EVERY_S \
                and sheet.writer() and not os.environ.get('TODAY_NO_PLAN_READ'):
            _mark_asked('plan', _plan_asked, now)
            sheet.spawn('plan', '--fresh')
    except Exception:  # noqa: BLE001
        pass


_notes_asked = {'at': 0}
NOTES_STALE_S = 600


def maybe_refresh_notes():


    try:
        import notes
        import sheet
        c = notes.kept() or {}
        now = time.time()
        stale = c.get('day') != sheet.today_here().isoformat() or now - (c.get('read') or 0) > NOTES_STALE_S
        if stale and now - _asked_at('notes', _notes_asked) > 60 and sheet.writer() and \
                not os.environ.get('TODAY_NO_PLAN_READ'):
            _mark_asked('notes', _notes_asked, now)
            p = subprocess.Popen([sys.executable, os.path.join(HERE, 'notes.py'), 'refresh'], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                 close_fds=True)
            threading.Thread(target=p.wait, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass


# process's memory (when a fresh read was last asked for, the Profile's copy) is a small file in the person's own
# state folder instead (mode 600), read and written whole.
def _state_file(name):
    import sheet
    return os.path.join(sheet.STATE, name)


def _read_state(name):
    try:
        with open(_state_file(name)) as f:
            v = json.load(f)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(name, obj):
    p = _state_file(name)
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        tmp = '%s.%d.tmp' % (p, os.getpid())
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(obj, f)
        os.replace(tmp, p)
    except OSError:
        pass


def _asked_at(key, mem):
    if TESTER is None:
        return mem['at']
    return float(_read_state('page-asked.json').get(key) or 0)


def _mark_asked(key, mem, now):
    if TESTER is None:
        mem['at'] = now
        return
    d = _read_state('page-asked.json')
    d[key] = now
    _write_state('page-asked.json', d)


def _spawn_self(*args):
    """This program in the background, detached (its own session, nothing of this request's), never waited for: the
    request's job ends at once and the work goes on, as an ingest's `replay all` does."""
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__)] + list(args), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError:
        pass


def deleted():

    try:
        import sheet
        return sheet.deleted_sets()
    except Exception:  # noqa: BLE001
        return {}


def summaries():
    """The sets with a replay page, a deleted set left out (its own page still opens for whoever has the link)."""
    out = []
    try:
        names = os.listdir(REPLAYS)
    except OSError:
        return out
    gone = deleted()
    for f in names:
        if not f.endswith('.json') or not REC_RE.match('/replay/%s.html' % f[:-5]) or f[:-5] in gone:
            continue
        if not os.path.isfile(os.path.join(REPLAYS, f[:-5] + '.html')):
            continue
        try:
            s = json.load(open(os.path.join(REPLAYS, f)))
            s['recording'] = f[:-5]
            out.append(s)
        except (OSError, ValueError):
            pass
    return out


def day_of(s):
    lab = s.get('labels') or {}
    d = str(lab.get('date') or '')
    if re.match(r'^\d{4}-\d{2}-\d{2}$', d):
        return d
    m = re.match(r'^\d+-(\d{4})(\d{2})(\d{2})-', s['recording'])
    return '%s-%s-%s' % m.groups() if m else ''


def stamp(s):
    m = re.match(r'^\d+-(\d{8})-(\d{4})', s['recording'])
    return (m.group(1) + m.group(2)) if m else ''


def esc(x):
    return html.escape(str(x if x is not None else ''), quote=True)


def index_page():
    sets = sorted(summaries(), key=lambda s: (stamp(s), s['recording']), reverse=True)
    days = []
    for s in sets:
        d = day_of(s)
        if not days or days[-1][0] != d:
            days.append((d, []))
        days[-1][1].append(s)
    body = []
    for d, ss in days:
        try:
            title = datetime.date.fromisoformat(d).strftime('%A %Y-%m-%d')
        except ValueError:
            title = d or 'No date'
        body.append('<h2>%s</h2><div class="tw"><table><tr><th>Time</th><th>Exercise</th><th>lb</th><th>Reps</th>'
                    '<th>Best</th><th>Last</th><th>Slowed</th></tr>' % esc(title))
        for s in ss:
            lab = s.get('labels') or {}

            # never the page's own count (the summary's "reps") nor an older row's maths count
            reps = str(lab.get('reps', '')).strip() if (str(lab.get('actual', '')).strip() or today.sheet.count_source(
                lab.get('counted_by')) in ('said', 'plan')) else ''
            if str(lab.get('partials', '')).strip() not in ('', '0'):
                reps += ' +%s' % lab['partials']
            said = str(lab.get('actual', '')).strip()
            sl = str(lab.get('slowed', '')).strip()
            body.append('<tr><td><a href="/replay/%s.html">%s</a></td><td><a href="/replay/%s.html">%s</a></td>'
                        '<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                            esc(s['recording']), esc(lab.get('time') or s['recording'][-4:]), esc(s['recording']),
                            esc(lab.get('exercise') or 'no name'), esc(lab.get('weight')),
                            esc(reps) + ('<br><small>you said %s</small>' % esc(said) if said else ''),
                            esc(lab.get('best')), esc(lab.get('last')), esc(sl + '%' if sl else '')))
        body.append('</table></div>')
    if not sets:
        body.append('<p>No replays yet.</p>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-'
            'width, initial-scale=1"><meta name="robots" content="noindex"><title>Set replays</title><style>'
            ':root{color-scheme:light dark;--ink2:#666;--grid:#e7e7e7}@media (prefers-color-scheme:dark){:root{--ink2:#9c9c9c;'
            '--grid:#303030}}body{margin:0;font:14px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}'
            'main{max-width:760px;margin:0 auto;padding:10px 12px 40px}h1{font-size:19px}h2{font-size:15px;margin:18px 0 4px}'
            '.tw{overflow-x:auto}table{border-collapse:collapse;width:100%%;font-size:13px}th,td{text-align:right;'
            'padding:5px 4px;border-bottom:1px solid var(--grid);white-space:nowrap}th:nth-child(-n+2),td:nth-child(-n+2)'
            '{text-align:left}td:nth-child(2){white-space:normal}th{color:var(--ink2);font-weight:normal}'
            'p.sub{color:var(--ink2);font-size:12.5px}small{color:var(--ink2)}a.today{display:inline-flex;min-height:40px;'
            'align-items:center;font-size:14px;text-decoration:none}</style></head><body><main><a class="today" '
            'href="/today">\u2039 Today</a><h1>Set replays</h1>'
            '<p class="sub">Every recorded set, newest first. Speeds are the bar\'s, in m/s (best and last full rep); '
            '"slowed" is the last rep against the best. Tap a set to watch it.</p>'
            '<a class="today" href="/replay/heights">Every set\'s bar height graph on one page \u203a</a>%s</main></body></html>'
            % ''.join(body))


DELETED_WORDS = ('This set was deleted %s%s: it is not in the log, and the coach does not see it. Its recording is '
                 'kept, so it can be put back from its day on the Today page.')


def deleted_banner(body, rec):

    v = deleted().get(rec)
    if not v:
        return body
    when_ = time.strftime(' (%Y-%m-%d %H:%M)', time.localtime(v['at'])) if v.get('at') else ''
    day = ((v.get('what') or {}).get('date') or '')
    link = ('<a href="/today?day=%s">%s</a>' % (esc(day), 'its day') if DAY_RE.match(day) else 'its day')
    words = esc(DELETED_WORDS % (v.get('by') or '', when_)).replace('its day', link, 1)
    bar = ('<div role="note" id="deleted-note" style="margin:0;padding:10px 12px;background:#fdecea;color:#5f1d1d;'
           'font:14px/1.4 system-ui,-apple-system,sans-serif;border-bottom:1px solid #f3c3bf"><b>Deleted.</b> %s</div>'
           % words).encode('utf-8')
    m = re.search(rb'<body[^>]*>', body)
    return body[:m.end()] + bar + body[m.end():] if m else bar + body


class Request:
    """One request: method, the address as asked (path and query), the request's headers (anything with .get, by name,
    any case), the caller's address, and a way to read n bytes of the body."""

    def __init__(self, method, path, headers, client, read):
        self.method, self.path, self.headers, self.client, self.read = method, path, headers, client, read


class Reply:
    """status, headers (in order, as sent; the Date line is the socket handler's), body, and whether the connection is
    closed after it."""

    def __init__(self, status, headers=(), body=b'', close=False):
        self.status, self.headers, self.body, self.close = status, list(headers), body, close


# Tester mode (set by `replay_server.py page`, never by a browser): one person's pages on the testers' service. The
# front has signed the person in and checked a write's header and origin; the job is not told who they are.
TESTER = None
TESTER_GET = ('/', '/today', '/today/data.json', '/today/history.json', '/replay', '/replay/', '/replay/heights',
              '/workout-buddy-process.html')
TESTER_WRITES = ('/today/answer', '/today/placement', '/today/bar', '/today/sides', '/today/end-note', '/today/facts',
                 '/today/delete', '/today/restore', '/today/set-setup', '/today/movement')
TESTER_MAX_POST = 16 * 1024


service_words = today_page.service_words   # (tester mode) words naming this machine say "the service"


def _bare(code, extra=None, close=False):
    h = [('Content-Length', '0'), ('Cache-Control', 'no-store')] + list((extra or {}).items())
    return Reply(code, h, b'', close)


def _page(body, csp=True):
    b = body.encode('utf-8') if isinstance(body, str) else body
    h = [('Content-Type', 'text/html; charset=utf-8'), ('Content-Length', str(len(b))), ('Cache-Control', 'no-store'),
         ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'), ('X-Robots-Tag', 'noindex')]
    if csp:
        h.append(('Content-Security-Policy', CSP))
    return Reply(200, h, b)


def _json(code, obj, close=False):
    b = json.dumps(obj, separators=(',', ':')).encode()
    return Reply(code, [('Content-Type', 'application/json; charset=utf-8'), ('Content-Length', str(len(b))),
                        ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                        ('Referrer-Policy', 'no-referrer')], b, close)


def _refused(req):
    return TESTER is None


def _host_ok(req):
    return TESTER is not None


def day_asked(path):
    """The ?day= of the address (one YYYY-MM-DD, nothing else), '' for today, or None when it is not that."""
    q = path.split('?', 1)[1] if '?' in path else ''
    if not q:
        return ''
    qs = urllib.parse.parse_qs(q, keep_blank_values=True)
    if set(qs) != {'day'} or len(qs['day']) != 1 or not DAY_RE.match(qs['day'][0]):
        return None
    try:
        datetime.date.fromisoformat(qs['day'][0])
    except ValueError:
        return None
    return qs['day'][0]


def _today_get(req, path):
    if not _host_ok(req):
        return _bare(404)
    day = day_asked(req.path)
    if day is None:
        return _bare(404)
    try:
        model = today.day_model(day or None)
    except ValueError:
        return _bare(404)
    model = with_profile(with_coach(model), refresh=path != '/today/data.json')
    if path == '/today/data.json':
        return _json(200, model)
    maybe_refresh_plan()
    maybe_refresh_notes()
    # A tester has no always-running sheet worker. Pick up new learning state on
    # opening Today, including the first visit after carrying a history over.
    if TESTER is not None:
        import sheet
        sheet.spawn_exercises_sync()
    b = (today_page.page(model, tester=True) if TESTER is not None else today_page.page(model)).encode('utf-8')
    return Reply(200, [('Content-Type', 'text/html; charset=utf-8'), ('Content-Length', str(len(b))),
                       ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                       ('Referrer-Policy', 'no-referrer'), ('X-Robots-Tag', 'noindex'),
                       ('Content-Security-Policy', CSP_TODAY)], b)


def _replay_path(rec):
    """Use the same file boundary for a history link and for serving the page."""
    p = os.path.join(REPLAYS, rec + '.html')
    if TESTER is not None:
        base = os.path.realpath(REPLAYS)
        real = os.path.realpath(p)
        if os.path.dirname(real) != base or not os.path.isfile(real) or not os.access(real, os.R_OK):
            return None
        return real
    return p


def replay_file(rec):
    """The bytes of one set's page, or None."""
    p = _replay_path(rec)
    if p is None:
        return None
    try:
        with open(p, 'rb') as f:
            body = f.read()
    except OSError:
        return None
    # Include the recording's saved setup even on an older page. Reading a replay
    # never regenerates it, requests sheet access or changes any measurements.
    marker = b'<p class="when">'
    if marker not in body:
        return body
    import sheet
    lab = (sheet.replay_info(rec) or {}).get('labels') or {}
    if not isinstance(lab, dict):
        return body
    row = dict(Recording=rec, Date=lab.get('date'), Exercise=lab.get('exercise'))
    setup = today.recorded_setup(row)
    words = today_page.setup_words(setup)
    if not words:
        return body
    note = '<p class="how">%s</p>' % esc(words)
    if setup.get('concentric_is') == 'down' and lab.get('concentric') != 'down':
        note += '<p class="warn">The stick moves down during effort. Speeds still describe upward travel.</p>'
    return body.replace(marker, note.encode() + marker, 1)


def _history_get(req):
    """Only the signed-in page job can request a full read of its own sheet."""
    if TESTER is None or '?' in req.path:
        return _bare(404)
    import history
    import sheet
    try:
        rows = sheet.read_table('Sets')
    except sheet.SheetError as e:
        if 'no such tab' not in str(e):
            return _json(503, dict(ok=False, why='Could not read history. Try again in a moment.'))
        rows = []

    days = history.Days(rows)
    log, exercises, periods = [], [], {}
    for d in days.days:
        if d > days.today:
            break
        day = d.isoformat()
        warm = days.day(d)['warm']
        sets = []
        for s in days.by_day[d]:
            if s['key']:
                periods.setdefault(s['key'], {})[d] = day
            item = {k: s.get(k) for k in ('rec', 'time', 'exercise', 'key', 'weight', 'reps', 'done_reps', 'runs',
                                           'sides', 'source', 'setup', 'actual_variation', 'planned_variation')}
            rec = s['rec']
            item['warm'] = rec in warm
            item['replay'] = '/replay/%s.html' % rec if sheet.REC_RE.fullmatch(rec) and _replay_path(rec) else ''
            sets.append(item)
        log.append(dict(day=day, sets=sets))

    names = days.names()
    for key, per in periods.items():
        figures = history.figures(days, key, per)
        sessions = [dict(day=day, top=f['top'], e1rm=f['e1rm'], top_rec=f['top_rec'], estimate_rec=f['estimate_rec'])
                    for day, f in figures.items()]
        exercises.append(dict(key=key, name=names[key], on=days.on(key, names[key]), sessions=sessions))
    weeks = history.consistency(days, days.days[0], days.today, 'week')['rows'] if log else []
    return _json(200, dict(today=days.today.isoformat(), weeks=weeks, exercises=exercises, days=log))


def _get(req):
    if _refused(req):
        return _bare(404)
    path = req.path.split('?', 1)[0]
    if TESTER is not None and path not in TESTER_GET and not REC_RE.match(path):
        return _bare(404)
    if path in ('/', '/today', '/today/data.json'):
        return _today_get(req, path)
    if path == '/today/history.json':
        return _history_get(req)
    if path == '/replay':
        return _bare(301, {'Location': '/replay/'})
    if path == '/replay/':
        return _page(index_page())
    if path == '/replay/heights':
        return _page(heights_page.page(REPLAYS, summaries(), day_of, stamp))
    m = REC_RE.match(path)
    if m:
        body = replay_file(m.group(1))
        if body is None:
            return _bare(404)
        if TESTER is not None and req.path.endswith('?inline=1'):
            # The stored replay is unchanged. Forward only navigation out of its sandbox.
            from testers.dashboard import REPLAY_NAV
            body += REPLAY_NAV.encode()
        return _page(deleted_banner(body, m.group(1)))
    return _bare(404)


def _other(req):
    if _refused(req):
        return _bare(404)
    writes = TESTER_WRITES if TESTER is not None else WRITES
    return _bare(405, {'Allow': 'POST' if req.path.split('?', 1)[0] in writes else 'GET'}, close=True)


def _road(client):
    return 'the service'


def _post(req):
    if _refused(req):
        return _bare(404)
    path = req.path.split('?', 1)[0]
    writes = TESTER_WRITES if TESTER is not None else WRITES
    if path not in writes:
        known = TESTER_GET if TESTER is not None else ('/', '/today', '/today/data.json', '/today/coach-waiting.json',
                                                       '/replay', '/replay/', '/workout-buddy-process.html')
        if path in known or REC_RE.match(path):
            return _other(req)                  # an address that exists, for GET only: 405 as before
        return _bare(404, close=True)
    if '?' in req.path:
        return _bare(400, close=True)
    try:
        n = int(req.headers.get('Content-Length', ''))
    except ValueError:
        return _bare(411, close=True)
    if n < 0 or n > (TESTER_MAX_POST if TESTER is not None else MAX_POST):
        return _bare(413, close=True)
    try:
        body = json.loads(req.read(n).decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return _json(400, {'ok': False, 'why': 'not JSON'}, close=True)
    if not isinstance(body, dict):
        return _json(400, {'ok': False, 'why': 'not a JSON object'}, close=True)
    day = body.get('day')
    if day is not None and (not isinstance(day, str) or not DAY_RE.match(day)):
        return _json(400, {'ok': False, 'why': 'bad day'}, close=True)
    road = _road(req.client)
    try:
        with _write_lock:
            line = WRITES[path](body)
        extra = {}
        if isinstance(line, tuple):
            line, extra = line
    except ValueError as e:
        today.log('%s refused (%s): %s' % (path, road, e))
        return _json(400, {'ok': False, 'why': str(e)}, close=True)
    except Exception as e:  # noqa: BLE001
        today.log('%s failed (%s): %s' % (path, road, type(e).__name__))
        why = 'the service could not save it'
        return _json(500, {'ok': False, 'why': service_words(why) if TESTER is not None else why}, close=True)
    today.log('%s (%s): %s' % (path, road, line))
    if path in EXERCISE_WRITES:

        # in the background (written only when its rows changed; never in this request's time)
        try:
            import sheet
            sheet.spawn_exercises_sync()
        except Exception:  # noqa: BLE001
            pass
    try:
        model = with_profile(with_coach(today.day_model(day)), refresh=False)
    except ValueError:
        model = None
    out = {'ok': True, 'day': model}
    out.update(extra)
    return _json(200, out, close=True)


def answer(req):

    if req.method == 'GET':
        return _get(req)
    if req.method == 'POST':
        return _post(req)
    return _other(req)


def w_answer(b):
    if set(b) - {'recording', 'reps', 'day'}:
        raise ValueError('unknown field')
    rec = b.get('recording')
    today.answer(rec, b.get('reps'))
    return 'answer for %s: %s' % (rec, b.get('reps'))


def w_placement(b):
    if set(b) - {'exercise', 'on', 'cm', 'usb', 'day'}:
        raise ValueError('unknown field')
    e = today.set_placement(b.get('exercise'), b.get('on'), b.get('cm'), b.get('usb'))
    today.set_asked(b.get('exercise'))
    return 'stick placement saved: %s%s' % (e['on'], (', %s cm, USB end %s' % (e['cm'], e['usb']))
                                            if e['on'] == 'bar' and e.get('usb') else '')


def w_bar(b):
    if set(b) - {'bar_lb', 'plates', 'day'}:
        raise ValueError('unknown field')
    s = today.set_bar(b.get('bar_lb'), b.get('plates'))
    return 'bar %g, plates %s' % (s['bar_lb'], ', '.join('%g' % p for p in s['plates']))


def w_end_note(b):


    if set(b) - {'id', 'day'}:
        raise ValueError('unknown field')
    nid = b.get('id')
    if isinstance(nid, bool) or not isinstance(nid, (str, int)) or not re.fullmatch(r'\d{1,6}', str(nid)):
        raise ValueError('bad note id')
    import notes
    import sheet
    w = sheet.writer()
    if not w:
        raise ValueError('the sheet is not connected')
    try:
        j, already = notes.end(w, str(nid), notes.BY_PAGE, sheet.read_sets())
    except notes.NoteError as e:
        notes.drop_kept(nid)
        raise ValueError(str(e).split('. ')[0])
    except sheet.SheetError:
        raise ValueError('the sheet did not answer; try again in a minute')
    notes.drop_kept(nid)
    return 'note %s %s' % (nid, 'had already ended' if already else 'ended')


def w_sides(b):

    if set(b) - {'exercise', 'on', 'day'}:
        raise ValueError('unknown field')
    st = today.set_sides(b.get('exercise'), b.get('on'))
    today.set_asked(b.get('exercise'))
    return 'one side at a time: %s' % ('on' if st['one_side_at_a_time'] else 'off')


def w_facts(b):


    if set(b) - {'exercise', 'concentric', 'starts', 'asked', 'day', 'machine'}:
        raise ValueError('unknown field')
    if 'asked' in b and b['asked'] is not True:
        raise ValueError('bad asked')
    if not {'concentric', 'starts', 'asked', 'machine'}.intersection(b):
        raise ValueError('nothing to set')
    for k in ('concentric', 'starts', 'machine'):
        if k in b and not isinstance(b[k], str):
            raise ValueError('bad %s' % k)
    fx = today.set_facts(b.get('exercise'), concentric=b.get('concentric'), starts=b.get('starts'), machine=b.get('machine'))
    today.set_asked(fx['exercise'])
    if 'machine' in b:
        return 'machine saved'
    if 'concentric' not in b and 'starts' not in b:
        return 'asked about'
    direction = fx['concentric'] if fx['concentric_stated'] else 'not stated'
    return 'facts saved: concentric %s, starts %s' % (direction, fx['starts'] or 'from the movement')


def w_movement(b):
    """One explicit scope. Do not let a missing or stale recording become a default change."""
    if 'recording' in b:
        if set(b) != {'day', 'recording', 'exercise', 'movement'} or not all(
                isinstance(b[k], str) for k in ('day', 'recording', 'exercise')):
            raise ValueError('Choose one set and describe its movement.')
        if not any(s['rec'] == b['recording'] and s['exercise'] == b['exercise'] for s in today.sets_of(b['day'])):
            raise ValueError('That set is no longer on this day. Refresh the page.')
        today.correct_movement(dict(Recording=b['recording'], Exercise=b['exercise'], Date=b['day']), b['movement'])
        return 'movement corrected for one recording'
    if set(b) - {'day'} != {'exercise', 'variation', 'movement'}:
        raise ValueError('Choose an exercise and variation for upcoming sets.')
    today.set_movement(b['exercise'], b['variation'], b['movement'])
    return 'movement saved for upcoming sets'


def w_set_setup(b):
    """An explicit edit to a single visible recording, independent of upcoming defaults."""
    if set(b) != {'day', 'recording', 'exercise', 'setup'} or not all(
            isinstance(b[k], str) for k in ('day', 'recording', 'exercise')):
        raise ValueError('Choose a set and its setup.')
    if not any(s['rec'] == b['recording'] and s['exercise'] == b['exercise'] for s in today.sets_of(b['day'])):
        raise ValueError('That set is no longer on this day. Refresh the page.')
    today.correct_setup(dict(Recording=b['recording'], Exercise=b['exercise'], Date=b['day']), b['setup'])
    return 'setup corrected for one recording'


def w_delete(b):

    if set(b) - {'recording', 'day'}:
        raise ValueError('unknown field')
    r = today.delete(b.get('recording'))
    return 'set %s %s' % (r['recording'], 'was deleted already' if r['already'] else 'deleted')


def w_restore(b):
    """"Put back" on a deleted set: the set is shown again at once, its rows written to the sheet in the background."""
    if set(b) - {'recording', 'day'}:
        raise ValueError('unknown field')
    r = today.restore(b.get('recording'))
    return 'set %s put back' % r['recording']


def with_coach(model):
    model['coach'] = {'on': False, 'tester': True, 'apps': TESTER.get('apps') or []}
    return model


_profile = {'at': 0, 'busy': False, 'view': None, 'error': None}
_profile_lock = threading.Lock()
PROFILE_STALE_S = 60


def refresh_profile(wait=False):
    """Reads the Profile tab again (in a thread unless wait). Never raises: a failure is kept as a short reason."""
    with _profile_lock:
        if _profile['busy']:
            return
        _profile['busy'] = True

    def go():
        try:
            import sheet
            v = sheet.read_profile()
            _profile.update(view=profile_for_page(v), error=None)
        except Exception as e:  # noqa: BLE001 (the page never fails for this block)
            _profile['error'] = 'the sheet did not answer' if 'answer' in str(e) else type(e).__name__
            today.log('profile not read: %s' % type(e).__name__)
        finally:
            _profile['at'] = time.time()
            _profile['busy'] = False
    if wait:
        go()
    else:
        threading.Thread(target=go, daemon=True).start()


def profile_for_page(v):
    """sheet.profile_view -> what the page draws: each section's name, date, text or one line on what belongs there,
    and how many earlier versions the sheet keeps (never their words)."""
    import guide
    secs = []
    for x in v['sections']:
        if not x['key'] and not x['text']:
            continue
        secs.append({'name': x['section'], 'changed': x['changed'], 'text': x['text'],
                     'empty': guide.PROFILE_PAGE.get(x['section'], '') if not x['text'] else ''})
    return {'sections': secs, 'earlier': len(v['earlier']), 'old': v['layout'] == 'old'}


def with_profile(model, refresh=True):
    """The day's model with "profile": {"state": "ok", sections, earlier} from the copy in memory; "reading" before the
    first read; "error" when the sheet could not be read and no copy is held; "none" with no sheet address. A refresh
    is started when the copy is older than a minute (never waited for: the page's poll picks it up)."""
    if TESTER is not None:
        return _with_profile_file(model, refresh)
    try:
        import guide
        import sheet
        has = bool(sheet.writer())
        if refresh and has and not _profile['busy'] and time.time() - _profile['at'] > PROFILE_STALE_S and \
                not os.environ.get('TODAY_NO_PLAN_READ'):
            refresh_profile()
        if _profile['view'] is not None:
            pv = dict(_profile['view'], state='ok')
        elif not has:
            pv = {'state': 'none'}
        elif _profile['error']:
            pv = {'state': 'error', 'why': _profile['error']}
        else:
            pv = {'state': 'reading'}
        pv['words'] = {k: v for k, v in guide.PROFILE_PAGE.items() if k in ('title', 'how')}
        model['profile'] = pv
        if model.get('version'):
            import hashlib
            model['version'] = model['version'][:12] + hashlib.sha256(json.dumps(pv, sort_keys=True).encode()
                                                                      ).hexdigest()[:6]
    except Exception as e:  # noqa: BLE001
        today.log('profile block not shown: %s' % type(e).__name__)
    return model


PROFILE_FILE = 'page-profile.json'
PROFILE_BUSY_S = 120            # (tester mode) a read started this long ago and not finished is taken as dead


def _with_profile_file(model, refresh):
    """with_profile in tester mode: the copy is the file page-profile.json in the person's state ({"at", "view",
    "error", "busy"}), read again by a detached `replay_server.py profile-refresh` when older than a minute."""
    try:
        import guide
        import sheet
        has = bool(sheet.writer())
        c = _read_state(PROFILE_FILE)
        now = time.time()
        busy = now - float(c.get('busy') or 0) < PROFILE_BUSY_S
        if refresh and has and not busy and now - float(c.get('at') or 0) > PROFILE_STALE_S and \
                not os.environ.get('TODAY_NO_PLAN_READ'):
            _write_state(PROFILE_FILE, dict(c, busy=now))
            _spawn_self('profile-refresh')
        if isinstance(c.get('view'), dict):
            pv = dict(c['view'], state='ok')
        elif not has:
            pv = {'state': 'none'}
        elif c.get('error'):
            pv = {'state': 'error', 'why': str(c['error'])[:80]}
        else:
            pv = {'state': 'reading'}
        pv['words'] = {k: v for k, v in guide.PROFILE_PAGE.items() if k in ('title', 'how')}
        model['profile'] = pv
        if model.get('version'):
            import hashlib
            model['version'] = model['version'][:12] + hashlib.sha256(json.dumps(pv, sort_keys=True).encode()
                                                                      ).hexdigest()[:6]
    except Exception as e:  # noqa: BLE001
        today.log('profile block not shown: %s' % type(e).__name__)
    return model


def profile_refresh_file():
    """(tester mode, `replay_server.py profile-refresh`) reads the Profile tab and keeps it in page-profile.json."""
    c = _read_state(PROFILE_FILE)
    try:
        import sheet
        v = sheet.read_profile()
        c.update(view=profile_for_page(v), error=None)
    except Exception as e:  # noqa: BLE001
        c['error'] = 'the sheet did not answer' if 'answer' in str(e) else type(e).__name__
        today.log('profile not read: %s' % type(e).__name__)
    c['at'] = time.time()
    c.pop('busy', None)
    _write_state(PROFILE_FILE, c)


EXERCISE_WRITES = ('/today/placement', '/today/bar', '/today/sides', '/today/facts')
WRITES = {'/today/answer': w_answer, '/today/placement': w_placement, '/today/bar': w_bar, '/today/sides': w_sides,
          '/today/set-setup': w_set_setup, '/today/movement': w_movement,
          '/today/end-note': w_end_note, '/today/facts': w_facts,
          '/today/delete': w_delete, '/today/restore': w_restore}


APP_KEYS = {'id': 40, 'app': 80, 'since': 20}
TYPES = {'text/html; charset=utf-8', 'application/json; charset=utf-8'}


def with_nonce(body, nonce):


    low, out, i = body.lower(), [], 0
    attr = (' nonce="%s"' % nonce).encode('ascii')
    while True:
        a = low.find(b'<script', i)
        if a < 0:
            out.append(body[i:])
            return b''.join(out)
        b = a + len(b'<script')
        out += [body[i:b], attr]
        e = low.find(b'</script', b)
        i = len(body) if e < 0 else e
        out.append(body[b:i])


def page_job(raw):


    global TESTER
    try:
        q = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        q = None
    ok = isinstance(q, dict) and not set(q) - {'method', 'path', 'query', 'body', 'apps'}
    method, path, query, body, apps = (q.get(k) if ok else None for k in ('method', 'path', 'query', 'body', 'apps'))
    ok = ok and method in ('GET', 'POST') and isinstance(path, str) and path.startswith('/') and len(path) <= 2000 \
        and isinstance(query if query is not None else '', str) and len(query or '') <= 2000 \
        and isinstance(body if body is not None else '', str) and len((body or '').encode('utf-8')) <= TESTER_MAX_POST \
        and isinstance(apps if apps is not None else [], list) and len(apps or []) <= 50 \
        and not re.search(r'[\x00-\x20\x7f?#]', path) and not re.search(r'[\x00-\x20\x7f#]', query or '')
    for a in (apps or []) if ok else []:
        ok = ok and isinstance(a, dict) and set(a) <= set(APP_KEYS) and \
            all(isinstance(a.get(k, ''), str) and len(a.get(k, '')) <= n for k, n in APP_KEYS.items())
    if not ok:
        r = _bare(400)
    else:
        TESTER = {'apps': [{k: a.get(k, '') for k in APP_KEYS} for a in (apps or [])]}
        today.SERVICE_WORDS = True
        data = (body or '').encode('utf-8')
        hd = {'Content-Length': str(len(data))} if method == 'POST' else {}
        r = answer(Request(method, path + ('?' + query if query else ''), hd, '', lambda n: data[:n]))
    head = {k.lower(): v for k, v in r.headers}
    body, nonce = r.body, None
    if head.get('content-type', '').startswith('text/html'):
        nonce = secrets.token_urlsafe(18)
        body = with_nonce(body, nonce)
    out = {'status': r.status, 'type': head.get('content-type', ''), 'body64': base64.b64encode(body).decode('ascii')}
    if nonce:
        out['nonce'] = nonce
    if head.get('location'):
        out['location'] = head['location']
    sys.stdout.write(json.dumps(out, separators=(',', ':')) + '\n')
    return 0


def main(argv):
    if argv == ['page']:
        return page_job(sys.stdin.buffer.read(TESTER_MAX_POST * 2 + 64 * 1024))
    if argv == ['profile-refresh']:
        global TESTER
        TESTER = {}
        profile_refresh_file()
        return 0
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
