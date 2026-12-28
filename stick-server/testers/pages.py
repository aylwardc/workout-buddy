import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.parse

import connector as C      # sign / verify with the service's key, the kept accounts, the connections
import tester as T         # tester ids, the pages switch
import runner as R         # the page job, as the tester's own user
import installer

P = None                    # the page's module (signin_page.py binds itself here)
COOKIE = '__Host-wb_session'
LIFE = 30 * 86400           # a sign-in to the page lasts 30 days
GOOGLE_SCOPE = 'openid email'
STATE_SECONDS = 600
STARTS_A_MINUTE = 60        # /signin starts a minute, from everyone
STARTS_PER_CALLER = 6
PER_MINUTE = 120            # requests a minute from one signed-in person
WRITES_A_MINUTE = 30
BODY_MAX = 16 * 1024
JOB_TIMEOUT = 30
GETS = ('/today/devices.json', '/today/relay', '/today', '/today/data.json', '/today/history.json',
        '/replay', '/replay/', '/replay/heights', '/workout-buddy-process.html')
REC = re.compile(r'^/replay/([0-9]{1,5}(?:-[0-9]{8}-[0-9]{4})?(?:-[a-z0-9]{1,8})?)\.html$')    # replay_server's REC_RE
POSTS = ('/today/answer', '/today/placement', '/today/bar', '/today/sides', '/today/end-note', '/today/facts',
         '/today/delete', '/today/restore', '/today/set-setup', '/today/movement')
ACCOUNT_POSTS = ('/today/app-end', '/today/device-access')
OWN = ('/signin', '/signout') + ACCOUNT_POSTS
TYPES = ('text/html; charset=utf-8', 'application/json; charset=utf-8')

# the nonce the page job made for that one answer (these pages share an origin with the connector's Allow pages). An
# HTML answer with no good nonce (the service's own short pages, a job that gave none) allows no script at all.
CSP = ("default-src 'none'; script-src %s; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'; connect-src 'self'")
NONCE = re.compile(r'[A-Za-z0-9_-]{16,64}')
NOT_READY = ('<p>Today · <b>{}</b></p><p>Your host still needs to activate this account. '
             'Once it’s ready, come back to connect your coach through MCP before Wi-Fi setup.</p>'
             '<p><a href="/today?setup=1">Check again</a> · <a href="/signin?next=/today%3Fsetup%3D1">'
             'Switch account</a></p>')
NOT_JOINED = ('<p>This Google account has not joined the test.</p><p class="n">Only people who signed in with an '
              'invitation link can open their page. <a href="%s">Sign in with another account</a></p>')

_states = {}                # Google state -> {"next", "until", "hash": of the sign-in cookie's random value}
_starts = []
_starts_by = {}             # caller -> start times in the last minute
_hits = {}                  # sub -> request times in the last minute
_lock = threading.Lock()


def on():
    return T.pages_on()


def log(text):
    P._ready()
    p = P._path('pages.log')
    try:
        if os.path.getsize(p) > 512 * 1024:
            os.replace(p, p + '.1')
    except OSError:
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))


def origin():
    u = urllib.parse.urlsplit(P.PUBLIC)
    return ('%s://%s' % (u.scheme, u.netloc)).lower()


# ---------------------------------------------------------------------------------------------- answers
def csp(nonce=None, *, today=False, inline=False):
    policy = CSP
    if today:
        policy += "; frame-src 'self'"
    elif inline:
        policy = policy.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
    return policy % ("'nonce-%s'" % nonce if isinstance(nonce, str) and NONCE.fullmatch(nonce) else "'none'")


def _out(h, status, body=b'', ctype=None, extra=(), nonce=None):
    if isinstance(body, str):
        body = body.encode('utf-8')
    h.send_response(status)
    if ctype:
        h.send_header('Content-Type', ctype)
    h.send_header('Content-Length', str(len(body)))
    h.send_header('Cache-Control', 'no-store')
    h.send_header('X-Content-Type-Options', 'nosniff')
    h.send_header('Referrer-Policy', 'same-origin')
    path, _, query = h.path.partition('?')
    inline = status == 200 and query == 'inline=1' and REC.fullmatch(path) is not None
    h.send_header('X-Frame-Options', 'SAMEORIGIN' if inline else 'DENY')
    if ctype and ctype.startswith('text/html'):
        # The verified static page and its two ES modules are served byte-for-byte.
        kit = status == 200 and installer.PATHS.get(path) == 'index.html'
        policy = CSP % "'self'" if kit else csp(nonce, today=path == '/today', inline=inline)
        h.send_header('Content-Security-Policy', policy)
        h.send_header('X-Robots-Tag', 'noindex')
    for k, v in extra:
        h.send_header(k, v)
    h.end_headers()
    if body:
        h.wfile.write(body)


def _html(h, status, title, inner, extra=()):
    _out(h, status, P.page(title, inner), 'text/html; charset=utf-8', extra)


def _json(h, status, obj, extra=()):
    _out(h, status, json.dumps(obj, separators=(',', ':')), 'application/json; charset=utf-8', extra)


def session_cookie(sub):
    value = C.sign({'typ': 'session', 'sub': sub, 'iat': time.time(), 'exp': C.now() + LIFE,
                    'jti': secrets.token_urlsafe(12)})
    return cookie_line(value, LIFE)


def cookie_line(value, life):
    return '%s=%s; Max-Age=%d; Path=/; Secure; HttpOnly; SameSite=Lax' % (COOKIE, value, life)


# ---------------------------------------------------------------------------------------------- who is asking
def cookie_value(h):
    """The value of our cookie, or None (none, or more than one of that name)."""
    got = []
    for part in (h.headers.get('Cookie') or '').split(';'):
        k, _, v = part.strip().partition('=')
        if k == COOKIE:
            got.append(v.strip())
    return got[0] if len(got) == 1 else None


def session(h):
    """The Google sub of a good cookie, or None: signed with the service's key, not out of date, its account still
    kept, and issued after that account's "valid from" (sessions_from: end-sessions, a new join after forget)."""
    p = C.verify(cookie_value(h), 'session')
    if not p or not isinstance(p.get('sub'), str) or not isinstance(p.get('iat'), (int, float)):
        return None
    acct = C.account(p['sub'])
    if not acct or acct.get('sub') != p['sub']:
        return None
    try:
        since = float(acct.get('sessions_from') or 0)
    except (TypeError, ValueError):
        return None
    return p['sub'] if p['iat'] >= since else None


def over(sub, write=False):
    """True when this person has made PER_MINUTE requests in the last minute (WRITES_A_MINUTE writes); else counted."""
    t = time.time()
    with _lock:
        hs = [x for x in _hits.get(sub, []) if t - x < 60]
        ws = [x for x in _hits.get((sub, 'w'), []) if t - x < 60]
        _hits[sub], _hits[(sub, 'w')] = hs, ws
        if len(hs) >= PER_MINUTE or (write and len(ws) >= WRITES_A_MINUTE):
            return True
        hs.append(t)
        if write:
            ws.append(t)
        return False


def safe_next(nxt):
    """A local path to go to after signing in (one "/", then no "/" or "\\"), else /today."""
    if not isinstance(nxt, str) or len(nxt) > 1000 or not nxt.startswith('/') or nxt.startswith('//') or \
            '\\' in nxt or re.search(r'[\x00-\x20\x7f]', nxt):
        return '/today'
    u = urllib.parse.urlsplit(nxt)
    if u.scheme or u.netloc:
        return '/today'
    return nxt


# ---------------------------------------------------------------------------------------------- the apps connected
app_id = C.app_id


def apps_for(sub):
    """The live connections of this account through the connector: [{"id", "app", "since"}], oldest first."""
    out = []
    for conn, r in sorted(C.rows().items(), key=lambda kv: kv[1].get('made', 0)):
        if r.get('sub') == sub and C.live(r) and r.get('tokens'):
            out.append({'id': app_id(conn), 'app': C.clean(r.get('app'), 60) or 'An unnamed app',
                        'since': time.strftime('%Y-%m-%d', time.localtime(r.get('made', 0)))})
    return out


def masked_account(sub):
    return P.masked((C.account(sub) or {}).get('email'))


def devices(h, sub):
    import pairing as PR
    apps = apps_for(sub)
    out = []
    for sid, row in PR.sticks().items():
        if not C.DC.active(row, sub):
            continue
        report = row.get('device', {})
        access = {app_id(k): v for k, v in row.get('permissions', {}).items()}
        # The name shown in Settings → Version uses the last four digits, unlike the random pairing ID.
        chip = row.get('chip', '')
        name = 'stick-' + chip[-4:].lower() if re.fullmatch('[0-9a-fA-F]{12}', chip) else None
        out.append(dict(stick=sid, name=name, uploads=C.DC.recent_uploads(row, C.now()),
                        age=C.now()-report['at'] if report else None,
                        report={k: report[k] for k in ('wifi', 'direct', 'background', 'pending_sets', 'relay',
                                                           'calibrated', 'plan_id', 'plan_rows', 'standby_s', 'timer_wake',
                                                           'plugged', 'poll_s', 'screen_on')
                                if k in report},
                        apps=[dict(app, scopes=access.get(app['id'], [])) for app in apps]))
    return _json(h, 200, {'account': masked_account(sub), 'apps': apps, 'devices': out})


def device_access(h, sub, text):
    try:
        b = json.loads(text)
    except (ValueError, RecursionError):
        b = None
    if (not isinstance(b, dict) or set(b) != {'stick', 'id', 'scopes'} or
            not isinstance(b['stick'], str) or not isinstance(b['id'], str) or
            not isinstance(b['scopes'], list) or
            any(s not in C.DC.SCOPE.values() for s in b['scopes']) or
            len(b['scopes']) != len(set(b['scopes']))):
        return _json(h, 400, {'ok': False, 'why': 'Invalid permissions.'})
    conn = next((k for k, r in C.rows().items() if r.get('sub') == sub and app_id(k) == b['id']), None)
    if not conn or not C.DC.change_access(sub, b['stick'], conn, b['scopes']):
        return _json(h, 400, {'ok': False, 'why': 'Check your paired stick and connected app.'})
    return _json(h, 200, {'ok': True})


def app_end(h, sub, body):
    try:
        b = json.loads(body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return _json(h, 400, {'ok': False, 'why': 'not JSON'})
    if not isinstance(b, dict) or set(b) - {'id', 'day'} or not isinstance(b.get('id'), str) or \
            not re.fullmatch(r'[0-9a-f]{16}', b['id']):
        return _json(h, 400, {'ok': False, 'why': 'bad connection id'})

    def end(rs):
        for conn, r in rs.items():
            if r.get('sub') == sub and app_id(conn) == b['id'] and not r.get('ended'):
                r['ended'] = C.now()
                return r.get('app') or ''
        return None
    app = C.change(end)
    if app is None:
        return _json(h, 400, {'ok': False, 'why': 'that connection has already ended'})
    C.log('connection ended on the Today page: "%s"' % C.clean(app, 60))
    log('an app connection ended by its owner (tester %s)' % (T.for_sub(sub) or '-'))
    return _json(h, 200, {'ok': True})


# ---------------------------------------------------------------------------------------------- Google sign-in
def caller(h):
    """Who is starting a sign-in: Cloudflare's Cf-Connecting-Ip (the service listens on 127.0.0.1 behind the tunnel),
    else the address the request came from (the tests)."""
    ip = (h.headers.get('Cf-Connecting-Ip') or '').strip()
    return ip[:64] if ip else h.client_address[0]


def _hash(n):
    return hashlib.sha256(('wb-signin\n' + n).encode()).hexdigest()


def start(h, q):


    nxt = safe_next(q.get('next'))
    g = P.client()
    if not g:
        return _html(h, 503, 'Workout Buddy', P.NOT_SET)
    now, who = time.time(), caller(h)
    with _lock:
        _starts[:] = [t for t in _starts if now - t < 60]
        for k in list(_starts_by):
            _starts_by[k] = [t for t in _starts_by[k] if now - t < 60]
            if not _starts_by[k]:
                del _starts_by[k]
        mine_ = _starts_by.setdefault(who, [])
        if len(_starts) >= STARTS_A_MINUTE or len(mine_) >= STARTS_PER_CALLER:
            busy = True
        else:
            busy = False
            _starts.append(now)
            mine_.append(now)
        if not mine_:
            del _starts_by[who]
        for s in [s for s, v in _states.items() if v['until'] < now]:
            del _states[s]
        if not busy:
            n = secrets.token_urlsafe(24)
            state = secrets.token_urlsafe(24)
            _states[state] = {'next': nxt, 'until': now + STATE_SECONDS, 'hash': _hash(n)}
    if busy:
        return _html(h, 429, 'Workout Buddy', '<p>Too many tries just now. Wait a minute.</p>', [('Retry-After', '60')])
    value = C.sign({'typ': 'signin', 'n': n, 'exp': C.now() + STATE_SECONDS})
    _out(h, 302, extra=[('Location', P.G_AUTH + '?' + urllib.parse.urlencode({
        'client_id': g['client_id'], 'redirect_uri': P.PUBLIC + '/google/callback', 'response_type': 'code',
        'scope': GOOGLE_SCOPE, 'prompt': 'select_account', 'state': state})),
        ('Set-Cookie', cookie_line(value, STATE_SECONDS))])


def owns(state):
    with _lock:
        return bool(state) and state in _states


def google_back(h, q):
    """Google came back to /google/callback with a page sign-in's state. Answered only for the browser that started
    it (its "signin" cookie); every refusal clears the cookie."""
    title = 'Workout Buddy: your page'
    clear = [('Set-Cookie', cookie_line('', 0))]
    with _lock:
        r = _states.pop(q.get('state', ''), None)
    if not r or r['until'] < time.time():
        return _html(h, 400, title, '<p>That sign-in took too long or was not started here. '
                                    '<a href="/signin">Sign in again</a></p>', clear)
    p = C.verify(cookie_value(h), 'signin')
    if not p or not isinstance(p.get('n'), str) or not hmac.compare_digest(_hash(p['n']), r['hash']):
        log('a page sign-in refused: finished in another browser than the one that started it')
        return _html(h, 400, title, '<p>That sign-in was started in another browser. Sign in from this one: '
                                    '<a href="/signin">Sign in</a></p>', clear)
    if 'code' not in q:
        return _html(h, 200, title, '<p>You did not sign in, so your page is not shown. '
                                    '<a href="/signin">Sign in</a></p>', clear)
    g = P.client()
    if not g:
        return _html(h, 503, title, P.NOT_SET, clear)
    st, out = P.http('POST', P.G_TOKEN, form={'client_id': g['client_id'], 'client_secret': g['client_secret'],
                                              'code': q['code'], 'redirect_uri': P.PUBLIC + '/google/callback',
                                              'grant_type': 'authorization_code'})
    who = P.id_claims(out.get('id_token', '')) if isinstance(out, dict) else {}
    if st != 200 or not who.get('sub'):
        log('Google did not complete a page sign-in (HTTP %d)' % st)
        return _html(h, 502, title, '<p>Google did not complete the sign-in. <a href="/signin">Try again</a></p>',
                     clear)
    sub = who['sub']
    if not C.account(sub):
        log('page sign-in refused, not joined: %s' % P.masked(who.get('email')))
        retry = '/signin'
        if REC.fullmatch(r['next']) or r['next'] in ('/today?setup=1', '/install/'):
            retry += '?next=' + urllib.parse.quote(r['next'], safe='/')
        return _html(h, 403, 'Not joined', NOT_JOINED % retry, clear)
    log('signed in to the page: %s (tester %s)' % (P.masked(who.get('email')), T.for_sub(sub) or 'none yet'))
    _out(h, 302, extra=[('Location', r['next']), ('Set-Cookie', session_cookie(sub))])


# ---------------------------------------------------------------------------------------------- one request
def needs_sheet(method, path):


    return method == 'POST' or path.startswith('/today')


def mine(path):
    return path == '/install' or path in OWN or path in GETS or path in POSTS or REC.match(path) is not None or \
        path.startswith(('/today', '/replay', '/install/'))


def _write_ok(h):
    """A write from the page itself: its header and the service's own origin."""
    return h.headers.get('X-Today-Page') == '1' and (h.headers.get('Origin') or '').rstrip('/').lower() == origin()


def _read_body(h):
    """(status, body): the JSON body of a write, at most BODY_MAX, or an error status (answered by the caller)."""
    if (h.headers.get('Content-Type') or '').split(';')[0].strip().lower() != 'application/json':
        return 415, None
    try:
        n = int(h.headers.get('Content-Length', ''))
    except ValueError:
        return 411, None
    if n < 0 or n > BODY_MAX:
        h.close_connection = True
        return 413, None
    return 0, h.rfile.read(n)


def replay_entry(h, path, *, missing=False):
    """For a canonical replay path only. Never look up the recording or identify its owner here."""
    if not missing and session(h):
        # "Open in browser" can carry the address of this page instead of the original link.
        return _out(h, 302, extra=[('Location', path)])
    if missing:
        title = 'Replay unavailable'
        intro = 'This account can’t open that replay. Check which Google account you used with your coach.'
        action = 'Switch Google account'
    else:
        title = 'Open your replay'
        intro = 'Sign in with the same Google account you use with your coach.'
        action = 'Sign in with Google'
    # The link is deliberately the original, login-protected path with no extras.
    nonce = secrets.token_urlsafe(24)
    inner = f'''<p>{intro}</p>
<p><a class="b" href="/signin?next={path}">{action}</a></p>
<h2>Already signed in to Today?</h2>
<p>Copy the link and paste it in that browser. You can also open the set in Today and tap Replay.</p>
<button id="copy" type="button" hidden>Copy replay link</button>
<p id="hint" role="status" class="n">You can copy this address manually.</p>
<p id="replay" class="n" style="overflow-wrap:anywhere">{html.escape(origin() + path)}</p>
<style>#copy{{font:inherit;font-weight:600;color:inherit;background:transparent;border:1px solid currentColor;
padding:.6em 1em;border-radius:10px;cursor:pointer}}#replay{{user-select:all;-webkit-user-select:all}}</style>
<script nonce="{nonce}">
const copy = document.getElementById('copy'), hint = document.getElementById('hint');
if (navigator.clipboard?.writeText) {{
  copy.hidden = false;
  hint.textContent = '';
  copy.onclick = async () => {{
    try {{
      await navigator.clipboard.writeText(document.getElementById('replay').textContent);
      hint.textContent = 'Copied. Paste the link in the browser where you use Today.';
    }} catch (_) {{ hint.textContent = 'Press and hold the address below to copy it.'; }}
  }};
}}
</script>'''
    return _out(h, 404 if missing else 200, P.page(title, inner), TYPES[0], nonce=nonce)


def job_answer(h, tid, rc, out, err):
    """Passes on the job's status, content type, body and a local Location; anything else is a 502."""
    try:
        j = json.loads((out or '').strip().splitlines()[-1])
        st, ct, loc, nonce = j['status'], j.get('type') or '', j.get('location'), j.get('nonce')
        body = base64.b64decode(j['body64'], validate=True)
        ok = isinstance(st, int) and 100 <= st <= 599 and (ct == '' or ct in TYPES) and \
            (loc is None or (isinstance(loc, str) and safe_next(loc) == loc))
    except (ValueError, IndexError, KeyError, TypeError):
        ok = False
    if not ok:
        log('page job for tester %s: no answer (exit %d, %s)' % (tid, rc, C.clean(R._last(err), 80)))
        return _html(h, 502, 'Workout Buddy', '<p>The page could not be made just now. Try again in a moment.</p>')
    if st == 404 and h.command == 'GET' and REC.fullmatch(h.path):
        return replay_entry(h, h.path, missing=True)
    return _out(h, st, body, ct or None, [('Location', loc)] if loc else (), nonce=nonce)


def serve(h):
    """Answer one of ours on the page's handler h. False: not one of ours (or the pages are off)."""
    path, _, query = h.path.partition('?')
    if not mine(path) or not on():
        return False
    if h.command not in ('GET', 'POST'):
        _out(h, 405, extra=[('Allow', 'GET, POST')])
        return True
    if path == '/signin':
        if h.command != 'GET':
            _out(h, 405, extra=[('Allow', 'GET')])
            return True
        args = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        if 'replay' in args:
            if not REC.fullmatch(args['replay']):
                _out(h, 404)
            else:
                replay_entry(h, args['replay'])
            return True
        start(h, args)
        return True
    if path == '/signout':
        if h.command != 'POST':
            _out(h, 405, extra=[('Allow', 'POST')])
        elif not _write_ok(h):
            _out(h, 403)
        else:
            _json(h, 200, {'ok': True}, [('Set-Cookie', cookie_line('', 0))])
        return True
    post = h.command == 'POST'
    if not post and h.path == '/install':
        # Relative module and firmware URLs need the directory slash.
        _out(h, 302, extra=[('Location', '/install/')])
        return True
    kit = installer.PATHS.get(h.path)  # exact URLs only, no query or user-supplied path
    known = (path in POSTS or path in ACCOUNT_POSTS) if post else (kit or path in GETS or REC.match(path) is not None)
    if not known:
        _out(h, 404)
        return True
    sub = session(h)
    if not sub:
        if post or path.endswith('.json') or (kit and kit != 'index.html'):
            _json(h, 401, {'ok': False, 'why': 'Sign in first.'})
        elif REC.fullmatch(h.path):
            _out(h, 302, extra=[('Location', '/signin?replay=' + h.path)])
        else:
            _out(h, 302, extra=[('Location', '/signin?next=' + urllib.parse.quote(h.path, safe='/'))])
        return True
    if over(sub, write=post):
        _json(h, 429, {'ok': False, 'why': 'Too many requests just now. Wait a minute.'}, [('Retry-After', '60')])
        return True
    body = b''
    if post:
        if not _write_ok(h):
            log('a write refused: not from the page')
            _out(h, 403)
            return True
        code, body = _read_body(h)
        if code:
            _out(h, code)
            return True
        if path == '/today/app-end':
            app_end(h, sub, body)
            return True
    tid = T.for_sub(sub)
    if kit:
        if not tid:
            _html(h, 403, 'Workout Buddy', '<p>Use your activated Workout Buddy account. '
                  '<a href="/signin?next=/install/">Switch Google account</a></p>')
            return True
        asset = installer.asset(path, T.public_base())
        if asset is None:
            _html(h, 503, 'USB installer unavailable',
                  '<p>There’s no verified installer available for this service right now. '
                  'Leave your stick as it is and try again later.</p>'
                  '<p>Already running Workout Buddy for this service? Continue with '
                  '<a href="/today?setup=1">Wi-Fi and pairing in Today</a>.</p>')
        else:
            _out(h, 200, *asset)
        return True
    if not tid:
        if post or path.endswith('.json'):
            _json(h, 404, {'ok': False, 'why': 'This account is awaiting activation.'})
        else:
            _html(h, 200, 'Workout Buddy: account activation', NOT_READY.format(html.escape(masked_account(sub))))
        return True
    try:
        text = body.decode('utf-8')
    except UnicodeDecodeError:
        _json(h, 400, {'ok': False, 'why': 'not JSON'})
        return True
    if path == '/today/devices.json':
        devices(h, sub)
        return True
    if path == '/today/device-access':
        device_access(h, sub, text)
        return True
    if path == '/today' and query == 'setup=1':
        query = ''  # the setup view is local to Today, preserve its URL through sign-in
    req = {'method': h.command, 'path': path, 'query': query, 'apps': apps_for(sub)}
    if post:
        req['body'] = text
    if path == '/today/relay':
        import phone_relay
        nonce = secrets.token_urlsafe(24)
        ids = [s['stick'] for s in C.paired_for(sub) if not s['ended']]
        _out(h, 200, phone_relay.render(nonce, ids), TYPES[0], nonce=nonce)
        return True
    try:
        rc, out, err = R.run(tid, 'page', [], stdin=json.dumps(req), timeout=JOB_TIMEOUT, pool='page', sub=sub,
                             token=needs_sheet(h.command, path))
    except R.Busy:
        log('page busy for tester %s' % tid)
        _json(h, 503, {'ok': False, 'why': 'Busy just now: try again in a moment.'}, [('Retry-After', '2')])
        return True
    job_answer(h, tid, rc, out, err)
    return True
