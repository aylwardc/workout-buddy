#!/usr/bin/env python3
'Invitation-only web service. Use wb invite for a new account.'


import base64, hmac, html, json, os, re, secrets, sys, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import invitations as I
import connector as C      # proof 3: the test connector at /mcp, whose sign-in passes through Google
import pairing as PR       # proof 4: a stick pairs through Google and is given its own key
import tester as T         # stage B1: each tester's own folder and environment
import front as F          # stage B1: a paired stick's Lift calls (/stick/lift/...), answered in its tester's folder
import runner as R         # stage B3: every tester's job run as that tester's own Unix user
import releases as RL      # stage C: the testers' program, offered to paired sticks as an update
import pages as PG

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
DIR = os.path.join(T.B3_BASE, 'service')
PUBLIC = os.environ['TESTERS_PUBLIC']
PORT = int(os.environ['TESTERS_PORT'])
with open(os.path.join(T.B3_BASE, 'site.json'), encoding='utf-8') as f:
    notices = json.load(f)
SITE = {key: '<p>%s</p>' % html.escape(notices[key]).replace('\n', '<br>')
        for key in ('about', 'terms', 'privacy')}
G_AUTH = os.environ.get('TESTERS_G_AUTH', 'https://accounts.google.com/o/oauth2/v2/auth')
G_TOKEN = os.environ.get('TESTERS_G_TOKEN', 'https://oauth2.googleapis.com/token')
G_REVOKE = os.environ.get('TESTERS_G_REVOKE', 'https://oauth2.googleapis.com/revoke')
G_SHEETS = os.environ.get('TESTERS_G_SHEETS', 'https://sheets.googleapis.com')
FILE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
SCOPE = 'openid email ' + FILE_SCOPE
SHEET_TITLE = 'Workout log (Workout Buddy test)'
STATE_SECONDS = 600
STARTS_A_MINUTE = 20

_states = {}            # state -> (invite code, good until, hash of browser cookie for reserved links)
_starts = []            # times of recent /google/start calls
_lock = threading.Lock()
C.P = PR.P = T.P = F.P = R.P = RL.P = PG.P = sys.modules[__name__]   # the connector, the pairing, the testers' folders and their front reach
                                                # this page's folder, client, accounts here


# ---------------------------------------------------------------------------------------------- files (mode 600)
def _path(*p):
    return os.path.join(DIR, *p)


def _ready():
    os.makedirs(_path('accounts'), mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)


def keep(path, obj):
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(obj, f)
    os.replace(path + '.tmp', path)


def load(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def client():
    return load(_path('google-web-client'))


def accounts():
    out = []
    for n in sorted(os.listdir(_path('accounts'))) if os.path.isdir(_path('accounts')) else []:
        if not n.endswith('.json'):
            continue
        a = load(_path('accounts', n))
        if a:
            out.append(a)
    return out


def masked(email):
    name, _, dom = (email or '?').partition('@')
    return (name[:2] + '***@' + dom) if dom else '?'


# ---------------------------------------------------------------------------------------------- Google
def http(method, url, form=None, body=None, bearer=None):
    data, headers = None, {}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    if bearer:
        headers['Authorization'] = 'Bearer ' + bearer
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw, code = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read(), e.code
    except (urllib.error.URLError, OSError):
        return 0, {}
    try:
        return code, (json.loads(raw.decode('utf-8')) if raw else {})
    except ValueError:
        return code, {}


def id_claims(id_token):
    """The name part of what Google's token call returned (it came straight from Google over a checked connection)."""
    try:
        mid = id_token.split('.')[1]
        who = json.loads(base64.urlsafe_b64decode(mid + '=' * (-len(mid) % 4)))
        return who if isinstance(who, dict) and C.valid_sub(who.get('sub')) else {}
    except Exception:
        return {}


def renew(acct):
    c = client()
    if not c:
        return None
    code, out = http('POST', G_TOKEN, form={'client_id': c['client_id'], 'client_secret': c['client_secret'],
                                            'refresh_token': acct['refresh_token'], 'grant_type': 'refresh_token'})
    return out.get('access_token') if code == 200 else None


def make_sheet(token, sid=None, remember=None):
    """A sheet with the real tabs, headers and Guide, no data. Returns its id, or None."""
    import sheet as S
    rows, _v = S.guide_rows()
    import guide as G
    if not sid:
        code, out = http('POST', G_SHEETS + '/v4/spreadsheets', bearer=token, body={
            'properties': {'title': SHEET_TITLE}, 'sheets': [{'properties': {'title': t}} for t in S.TAB_ORDER]})
        if code != 200 or 'spreadsheetId' not in out:
            return None
        sid = out['spreadsheetId']
        if remember:
            remember(sid)  # Retry the same sheet if the header write fails.
    data = [{'range': "'%s'!A1" % t, 'values': [S.TABLES[t]['headers']]} for t in S.TAB_ORDER if t != 'Guide']
    data.append({'range': "'Guide'!A1", 'values': [G.GUIDE_HEADERS] + [[r[k] for k in G.GUIDE_HEADERS] for r in rows]})
    code, _ = http('POST', G_SHEETS + '/v4/spreadsheets/%s/values:batchUpdate' % sid, bearer=token,
                   body={'valueInputOption': 'RAW', 'data': data})
    return sid if code == 200 else None


# ---------------------------------------------------------------------------------------------- pages
CSS = """
:root{color-scheme:light;--page:#f3f3f1;--bg:#fff;--ink:#191919;--ink2:#5f5f5f;--line:#e2e2df;--acc:#2370cd;--acc-ink:#fff}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--page:#101010;--bg:#1b1b1b;--ink:#efefef;--ink2:#a3a3a3;
 --line:#2c2c2c;--acc:#338ced;--acc-ink:#0b0b0b}}
html{background:var(--page);padding:12px}
body{font:16px/1.5 system-ui,sans-serif;max-width:34em;margin:1em auto;padding:1.2em;overflow-wrap:anywhere;
 background:var(--bg);border:1px solid var(--line);border-radius:16px;color:var(--ink)}
h1{font-size:24px;line-height:1.2;letter-spacing:-.5px;margin:0}h2{font-size:19px;margin-top:1.4em}
a{color:var(--acc)}a.b{display:inline-block;background:var(--acc);color:var(--acc-ink);padding:.75em 1.1em;
 border-radius:10px;text-decoration:none;font-weight:650}.n{color:var(--ink2);font-size:14px}li{margin:.35em 0}
"""


def page(title, inner):
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            'initial-scale=1"><meta name="robots" content="noindex"><title>%s</title><style>%s</style><h1>%s</h1>%s</html>'
            % (html.escape(title), CSS, html.escape(title), inner))


WELCOME = """<p>Join with the Google account you want to use for Today and your coach.
%s You can connect your coach through MCP before setting up the stick.</p>
<p class="n">This is a test of Workout Buddy for a few invited people. No promises: it may stop or lose things.</p>
<p>Signing in with Google lets this service do one thing in your Google account:</p>
<ul><li>make one sheet, "%s", and read and write <b>that sheet only</b>. It cannot see anything else in your Drive.</li>
<li>It also learns the email address you sign in with, to know the sheet is yours.</li></ul>
<p>On Google's screen the Google Drive line has a box beside it that starts <b>unticked</b>: tick it, or no sheet
can be made.</p>
<p><a class="b" href="/google/start?invite=%s">Sign in with Google</a></p>
<p class="n">The sheet is yours and stays yours. You can take this permission back at any time at
myaccount.google.com/connections.</p>"""
CLOSED = '<p>This page is for people with an invitation link. Yours is missing, used already or out of date.</p>'
FOOT = '<p class="n"><a href="/">About</a> · <a href="/privacy">Privacy</a> · <a href="/terms">Terms</a></p>'
NOT_SET = '<p>The sign-in is not set up yet.</p>'


class H(BaseHTTPRequestHandler):
    server_version = 'testers'
    sys_version = ''

    def log_message(self, *a):
        pass

    def _send(self, code, body, loc=None, cookie=None):
        b = body.encode()
        self.send_response(code)
        if loc:
            self.send_header('Location', loc)
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        if not C.serve(self) and not PR.serve(self) and not F.serve(self) and not PG.serve(self):
            self._send(404, page('Not found', ''))

    do_OPTIONS = do_POST

    def do_GET(self):
        if C.serve(self) or PR.serve(self) or F.serve(self) or PG.serve(self):
            return
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == '/':
            code = q.get('invite', '')
            invitation = I.lookup(code)
            if not invitation:
                return self._send(200, page('Workout Buddy', SITE['about'] + FOOT))
            intro = ('After consent, continue in Today.' if 'tid' in invitation else
                     'This older invitation needs your host to activate the account after sign-in.')
            return self._send(200, page('Workout Buddy: test', WELCOME % (
                intro, html.escape(SHEET_TITLE), urllib.parse.quote(code)) + FOOT))
        if u.path == '/privacy':
            return self._send(200, page('Workout Buddy: privacy', SITE['privacy'] + FOOT))
        if u.path == '/terms':
            return self._send(200, page('Workout Buddy: terms', SITE['terms'] + FOOT))
        if u.path == '/google/start':
            return self.start(q)
        if u.path == '/google/callback':
            return self.callback(q)
        self._send(404, page('Not found', ''))

    def start(self, q):
        c, code = client(), q.get('invite', '')
        invitation = I.lookup(code)
        if not invitation:
            return self._send(200, page('Workout Buddy: test', CLOSED))
        if not c:
            return self._send(503, page('Workout Buddy: test', NOT_SET))
        now = time.time()
        with _lock:
            _starts[:] = [t for t in _starts if now - t < 60]
            if len(_starts) >= STARTS_A_MINUTE:
                return self._send(429, page('Workout Buddy: test', '<p>Too many tries just now. Wait a minute.</p>'))
            _starts.append(now)
            for s in [s for s, (_, until, _) in _states.items() if until < now]:
                del _states[s]
            state = secrets.token_urlsafe(24)
            # Bind the callback to this browser before issuing a Today session. Keep an
            # existing session intact on denial. A random challenge alone is never a session.
            cookie = proof = None
            if 'tid' in invitation:
                nonce = PG.cookie_value(self) if PG.session(self) else None
                if not nonce:
                    nonce = secrets.token_urlsafe(24)
                    cookie = PG.cookie_line(nonce, STATE_SECONDS)
                proof = PG._hash(nonce)
            _states[state] = (code, now + STATE_SECONDS, proof)
        self._send(302, '', G_AUTH + '?' + urllib.parse.urlencode({
            'client_id': c['client_id'], 'redirect_uri': PUBLIC + '/google/callback', 'response_type': 'code',
            'scope': SCOPE, 'access_type': 'offline', 'prompt': 'consent', 'state': state}), cookie)

    def callback(self, q):
        if PG.owns(q.get('state', '')):
            return PG.google_back(self, q)
        if C.owns(q.get('state', '')):
            return C.google_back(self, q)
        if PR.owns(q.get('state', '')):
            return PR.google_back(self, q)
        with _lock:
            code, until, proof = _states.pop(q.get('state', ''), ('', 0, None))
        if (not code or until < time.time() or not I.lookup(code) or
                proof and not hmac.compare_digest(proof, PG._hash(PG.cookie_value(self) or ''))):
            return self._send(400, page('Workout Buddy: test', '<p>That sign-in took too long or was not started here. '
                                                                 'Open your invitation link again.</p>'))
        if 'code' not in q:
            return self._send(200, page('Workout Buddy: test', '<p>Nothing was allowed, so nothing was made. '
                                                                 'Open your invitation link again if you change your mind.</p>'))
        c = client()
        if not c:
            return self._send(503, page('Workout Buddy: test', NOT_SET))
        st, out = http('POST', G_TOKEN, form={'client_id': c['client_id'], 'client_secret': c['client_secret'],
                                              'code': q['code'], 'redirect_uri': PUBLIC + '/google/callback',
                                              'grant_type': 'authorization_code'})
        who = id_claims(out.get('id_token', '')) if isinstance(out, dict) else {}
        if st != 200 or not who.get('sub') or not out.get('access_token'):
            return self._send(502, page('Workout Buddy: test', '<p>Google did not complete the sign-in. Try again.</p>'))
        if FILE_SCOPE not in out.get('scope', '').split() or not out.get('refresh_token'):
            return self._send(200, page('Workout Buddy: test', '<p>The permission to make the sheet was not given (its box '
                                        'was left unticked), so nothing was made. Open your invitation link again and tick it.</p>'))
        try:
            sid, cookie = I.activate(code, who, out, proof is not None)
        except I.Closed:
            return self._send(400, page('Invitation unavailable',
                              '<p>That link has expired or was already claimed. Use the same account to retry.</p>'))
        except (I.Unavailable, OSError, ValueError):
            return self._send(503, page('Setup interrupted',
                              '<p>Reopen your invitation with the same Google account in a minute. '
                              'If that fails, contact your host.</p>'))
        next_step = ('Your account is ready.' if proof else
                     'Once your host activates this account, open Today with the same Google account.')
        self._send(200, page('You are signed in',
                             '<p>Workout Buddy account · <b>%s</b></p>'
                             '<p>%s</p>'
                             '<p><a class="b" href="/today?setup=1">Continue setup in Today</a></p>'
                             '<p>Connect your coach through MCP. Before it reads data, confirm the masked account '
                             'and app code in chat. For a new StickS3, Today includes a USB installer. '
                             'You can also set up the stick yourself.</p>'
                             '<p class="n">Your sheet “%s” is in your Google Drive. '
                             '<a href="https://docs.google.com/spreadsheets/d/%s/edit">Open sheet</a></p>'
                             % (html.escape(masked(who.get('email'))), next_step, html.escape(SHEET_TITLE),
                                urllib.parse.quote(sid))), cookie=cookie)


# ---------------------------------------------------------------------------------------------- commands
@T.account_lock()
def cmd_invite(note=''):
    inv = I.rows()
    code = secrets.token_urlsafe(9)
    inv[code] = {'made': time.strftime('%Y-%m-%d %H:%M'), 'until': time.time() + 7 * 86400, 'note': note[:80]}
    I.save(inv)
    print('%s/?invite=%s   (legacy, manual activation, one sign-in, good for 7 days)' % (PUBLIC, code))


def cmd_check(quiet=False):
    lines = []
    for a in accounts():
        tok = renew(a)
        ok = False
        if tok:
            st, _ = http('GET', G_SHEETS + '/v4/spreadsheets/%s/values/%s' % (a['sheet'], urllib.parse.quote("'Sets'!A1")), bearer=tok)
            ok = st == 200
        lines.append('%s  %s  signed in %s  key %s' % (time.strftime('%Y-%m-%d %H:%M'), masked(a.get('email')), a.get('first'),
                                                       'works, sheet read' if ok else ('renewed, sheet NOT read' if tok else 'NO LONGER WORKS')))
    with open(_path('check.log'), 'a') as f:
        for ln in lines:
            f.write(ln + '\n')
    if not quiet:
        print('\n'.join(lines) or 'nobody has signed in')
    return lines


@T.account_lock()
def cmd_forget(part):
    hit = [a for a in accounts() if part and part.lower() in a.get('email', '').lower()]
    if len(hit) != 1:
        raise SystemExit('%d people match: name one' % len(hit))
    data = I.rows()
    for r in data.values():
        if r.get('sub') == hit[0]['sub'] and not r.get('used'):
            r['used'] = 'forgotten'
    I.save(data)
    st, _ = http('POST', G_REVOKE, form={'token': hit[0]['refresh_token']})
    os.remove(_path('accounts', hit[0]['sub'] + '.json'))
    n = PR.end_for_sub(hit[0]['sub'])
    print('%s: key taken back at Google (HTTP %d) and deleted here; their sheet is untouched; %d stick(s) ended'
          % (masked(hit[0]['email']), st, n))


@T.account_lock()
def cmd_end_sessions(part):

    hit = [a for a in accounts() if part and part.lower() in a.get('email', '').lower()]
    if len(hit) != 1:
        raise SystemExit('%d people match: name one' % len(hit))
    p = _path('accounts', hit[0]['sub'] + '.json')
    a = load(p)
    a['sessions_from'] = time.time()
    keep(p, a)
    PG.log('every page sign-in of %s ended by command' % masked(hit[0].get('email')))
    print('%s: every page sign-in made before now no longer works' % masked(hit[0].get('email')))


def retry_uploads():
    # Probe without a Google token. Only a tester with outstanding work needs a writer.
    while True:
        try:
            for tid, _ in T.testers():
                try:
                    rc, out, _ = R.run(tid, 'retry-uploads', ['--check'], token=False, wait=0)
                    if rc:
                        F.log('upload check failed for %s (exit %d)' % (tid, rc))
                    elif int(out.strip()):
                        R.spawn(tid, 'retry-uploads', timeout=600)
                except R.Busy:
                    continue
        except Exception as e:
            F.log('upload checks interrupted (%s)' % type(e).__name__)
        time.sleep(60)


def serve():
    _ready()
    threading.Thread(target=retry_uploads, daemon=True).start()
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'serve':
        serve()
    elif cmd == 'invite':
        cmd_invite(' '.join(sys.argv[2:]))
    elif cmd == 'list' or cmd == 'check':
        _ready()
        cmd_check()
    elif cmd == 'forget' and len(sys.argv) > 2:
        cmd_forget(sys.argv[2])
    elif cmd == 'connections':
        C.cmd_connections()
    elif cmd == 'end-connections':
        C.cmd_end_connections()
    elif cmd == 'sticks':
        PR.cmd_sticks()
    elif cmd == 'forget-stick' and len(sys.argv) > 2:
        PR.cmd_forget_stick(sys.argv[2])
    elif cmd == 'end-sessions' and len(sys.argv) > 2:
        cmd_end_sessions(sys.argv[2])
    else:
        raise SystemExit(__doc__)
