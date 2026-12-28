import base64, fcntl, hashlib, hmac, html, json, os, re, secrets, subprocess, sys, threading, time, urllib.error, \
    urllib.parse, urllib.request
import device_control as DC
import tester as T            # (stage B2) each tester's folder and environment
import runner as R            # (stage B3) each job run as the tester's own Unix user

P = None                      # the page's module (signin_page.py binds itself here)

MCP_PATH = '/mcp'
SCOPE = 'test'
GOOGLE_SCOPE = 'openid email'
KNOWN_HOSTS = ('claude.ai', 'claude.com', 'agent.meta.ai')   # Muse returns to agent.meta.ai/api/hatch/oauth/callback
TTL_STATE = 600               # a sign-in at Google, start to return
TTL_CODE = 60                 # our authorization code
TTL_ACCESS = 3600
TTL_GRANT = 90 * 86400        # a connection lasts at most 90 days from its sign-in (a test)
TTL_CLIENT = 365 * 86400
UNUSED_DROP = 15 * 60         # a connection whose code was never traded is dropped after this
BODY_MAX = 16 * 1024
MCP_MAX = 384 * 1024  # 64 rows with notes and variations, including JSON Unicode escapes
NOTE_MAX = 200
CAPS = {'authorize': 20, 'register': 10, 'token': 60, 'mcp': 300, 'discovery': 300}   # a minute, from everyone
SUPPORTED = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05']
VERSION = ('0.5 (2026-12-17, self-service sign-up and browser install). '
           'Before: 0.4 (2026-12-17, check the account and app code before setup). '
           'Before: 0.3 (2026-12-16, paired device controls). '
           'Before: 0.2 (2026-12-12, stage B2: a tester\'s connection is served the coach\'s own tools on their own sheet). '
           'Before: 0.1 (2026-12-12, proof 3: the sign-in passes through Google)')
COACH_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'coach.py')
RUN_LIMIT = 60                # seconds a tool call may take (coach.py call in the tester's environment)
RUN_WRAP = []                 # tests only: a command put before tester-run (test_tester_coach.py: strace)
BUSY = 'The home server is busy with other testers\' jobs just now. Try again in a minute.'
ACCOUNT_GUIDE = (
    'For setup or an uncertain account, start with whoami. Show only the masked account and app code. Ask the owner to compare '
    'both with Today → Stick → Get started before start_chat or any writes, including notes and plans. '
    'Wait for confirmation. If missing, uncertain or different, stop. Have them switch account in Today '
    'or reconnect the intended MCP connector with the invited account, then repeat whoami. '
    'A saved authorization alone cannot identify this chat. Ask before saving or controlling anything. '
    'For setup, use start_chat and setup_status after confirmation. Give one short step at a time. '
    'Check what this stick displays even if the account already has history or pairings. '
    'For a factory-new StickS3, offer the installer in Today before Wi-Fi. The owner chooses the USB port '
    'and confirms the erase. Never reinstall a working stick for setup. If Buddy is already installed for this '
    'service, start with the Wi-Fi QR. The owner enters the password on the local page only. '
    'When the phone is back online, follow the pairing link or use Settings → Pair. Check Paired as '
    'against Today. Device permissions are optional and start off. '
    'If a chat replay link asks for sign-in again, copy it into the browser used for Today or open signed-in Today → Replay on that set. ')
DEVICE_GUIDE = (
    ' For device setup, use setup_status and recheck get_device_status before a command. A fresh '
    'plan_loaded=true means the loaded plan ID matched today’s sheet. A missing or null match needs manual '
    'verification. Never ask a user to repeat a set for an upload. Ask before making changes. '
    'Keep passwords, pairing links and Bluetooth codes out of chat. Check permissions for this app '
    'and stick in get_device_status. Match app_code to the four characters beside its name. Today → Stick → Coach permissions allows ongoing routine actions. '
    'Otherwise use Settings → Coach control for one-off help. Alerts always need separate permission. '
    'A dark screen can still receive requests. A sleeping radio checks about every 15 minutes. '
    'Ongoing requests expire after 20 minutes or sooner after delivery. Never promise immediate wake. '
    'For faster contact, press a button or use Settings → Coach standby (30 minutes, uses battery). '
    'For Wi-Fi use start_wifi_setup or Settings → Wi-Fi → Add a network. '
    'For venue login use Settings → Gym sign-in, scan the hotspot QR, sign in on the phone, press Side, '
    'then verify a fresh direct=1. For fallback use Today → Stick in Bluefy. A report is a snapshot. Verify outcomes '
    'by matching the request id and state. For calibration and firmware, tell the user to check '
    'the screen and confirm locally. A queued or unconfirmed action is never proof of success.')
INSTRUCTIONS = ("A test connector of Workout Buddy for invited testers. It exists to prove that the sign-in through "
                "Google works in this app. Use whoami to check the masked account before writing. "
                "The host must activate this account before workout setup. Only use add_test_note to write "
                "a line to the Notes tab if the owner asks.")

ROUTES = ('/.well-known/oauth-protected-resource', '/.well-known/oauth-protected-resource' + MCP_PATH,
          '/.well-known/oauth-authorization-server', '/oauth/register', '/oauth/authorize', '/oauth/token', MCP_PATH)
CORS = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Authorization, Content-Type, Accept, MCP-Protocol-Version, Mcp-Session-Id, '
                                        'Last-Event-ID',
        'Access-Control-Expose-Headers': 'WWW-Authenticate, MCP-Protocol-Version, Mcp-Session-Id',
        'Access-Control-Max-Age': '600'}

_lock = threading.RLock()
_states = {}                  # Google state -> the checked authorize request (memory only, used once)
_used = {}                    # authorization code id -> when it expires (a code works once)
_hits = {}                    # kind -> times of recent requests
_key_cache = {}


def now():
    return int(time.time())


def stamp(t=None):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(t if t is not None else now()))


# ---------------------------------------------------------------------------------------------- log, caps, files
def clean(s, n=100):
    s = re.sub(r'[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]', ' ', str(s or ''))
    return re.sub(r'\s+', ' ', s).strip()[:n]


def log(text):
    P._ready()
    p = P._path('connector.log')
    try:
        if os.path.getsize(p) > 512 * 1024:
            os.replace(p, p + '.1')
    except OSError:
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))


def over(kind):
    t = time.time()
    with _lock:
        h = [x for x in _hits.get(kind, []) if t - x < 60]
        _hits[kind] = h
        if len(h) >= CAPS[kind]:
            return True
        h.append(t)
        return False


def signing_key():
    """Made on first need, kept in the testers' folder (mode 600), never printed."""
    p = P._path('signing-key')
    with _lock:
        if p in _key_cache:
            return _key_cache[p]
        k = (P.load(p) or {}).get('key', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,100}', k):
            P._ready()
            k = secrets.token_urlsafe(32)
            P.keep(p, {'key': k})
            log('a signing key was made')
        _key_cache[p] = k.encode()
        return _key_cache[p]


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def sign(payload):
    body = _b64(json.dumps(payload, separators=(',', ':')).encode())
    return body + '.' + _b64(hmac.new(signing_key(), body.encode(), hashlib.sha256).digest())


def verify(token, typ):
    if not isinstance(token, str) or len(token) > 8192 or token.count('.') != 1:
        return None
    body, mac = token.split('.')
    try:
        if not hmac.compare_digest(_unb64(mac), hmac.new(signing_key(), body.encode(), hashlib.sha256).digest()):
            return None
        p = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    if not isinstance(p, dict) or p.get('typ') != typ or not isinstance(p.get('exp'), int) or p['exp'] <= now():
        return None
    return p


def client_hash(client_id):
    return _b64(hashlib.sha256(client_id.encode()).digest())[:22]


def change(fn):
    """Change connections.json under a file lock (the service and a command may both write it), written whole."""
    P._ready()
    fd = os.open(P._path('connections.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with _lock:
            rows = P.load(P._path('connections.json'), {})
            rows = rows if isinstance(rows, dict) else {}
            out = fn(rows)
            P.keep(P._path('connections.json'), rows)
            return out
    finally:
        os.close(fd)


def app_id(conn):
    """What the page knows a connection by (not the connection's own id)."""
    return hashlib.sha256(('wb-app\n' + conn).encode()).hexdigest()[:16]


def rows():
    r = P.load(P._path('connections.json'), {})
    return r if isinstance(r, dict) else {}


def live(r):
    return bool(r) and not r.get('ended') and r.get('made', 0) + TTL_GRANT > now()


def valid_sub(sub):
    # Never strip characters or truncate an identity to fit an account filename.
    return isinstance(sub, str) and re.fullmatch(r'[0-9A-Za-z]{1,64}', sub) is not None


def account(sub):
    if valid_sub(sub):
        a = P.load(P._path('accounts', sub + '.json'))
        if isinstance(a, dict) and a.get('sub') == sub:
            return a
    return None


# ---------------------------------------------------------------------------------------------- return addresses
def is_loopback(uri):
    try:
        u = urllib.parse.urlsplit(uri)
    except ValueError:
        return False
    return (u.scheme == 'http' and not u.fragment and
            re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?', u.netloc) is not None)


def redirect_ok(uri):
    """Only approved HTTPS callbacks and HTTP loopback for local tools."""
    if not isinstance(uri, str) or len(uri) > 2000 or re.search(r'[\s<>"\\]', uri):
        return False
    # Stable ChatGPT DCR callback for issuers which return iss (RFC 9207).
    if uri == 'https://chatgpt.com/connector_platform_oauth_redirect':
        return True
    # https://developers.google.com/connected-apps/mcp/oauth
    # One app ID, no extra path, query or fragment. Require this exact URI again at authorization.
    if re.fullmatch(r'https://oauth-redirect(?:-sandbox|-test)?\.googleusercontent\.com/[ra]/[A-Za-z0-9_-][A-Za-z0-9._~-]*', uri):
        return True
    if is_loopback(uri):
        return True
    try:
        u = urllib.parse.urlsplit(uri)
        port = u.port
    except ValueError:
        return False
    return (u.scheme == 'https' and (u.hostname or '') in KNOWN_HOSTS and '@' not in u.netloc and not u.fragment
            and port in (None, 443))


def redirect_registered(registered, uri):
    """Exactly one the client registered; a loopback address matches with its port ignored (RFC 8252)."""
    if uri in registered:
        return True
    if not is_loopback(uri):
        return False

    def strip(s):
        u = urllib.parse.urlsplit(s)
        return (u.hostname, u.path, u.query)
    return any(is_loopback(r) and strip(r) == strip(uri) for r in registered)


def host_of(uri):
    return urllib.parse.urlsplit(uri).netloc.lower()


def with_params(uri, params):
    u = urllib.parse.urlsplit(uri)
    q = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
    q += [(k, v) for k, v in params.items() if v is not None]
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, urllib.parse.urlencode(q), ''))


CHALLENGE = re.compile(r'^[A-Za-z0-9_-]{43}$')
VERIFIER = re.compile(r'^[A-Za-z0-9._~-]{43,128}$')


def pkce_ok(verifier, challenge):
    if not isinstance(verifier, str) or not VERIFIER.match(verifier):
        return False
    return hmac.compare_digest(_b64(hashlib.sha256(verifier.encode()).digest()), challenge)


# ---------------------------------------------------------------------------------------------- discovery
def origin():
    return P.PUBLIC


def mcp_url():
    return origin() + MCP_PATH


def protected_resource():
    return {'resource': mcp_url(), 'authorization_servers': [origin()], 'scopes_supported': [SCOPE],
            'bearer_methods_supported': ['header'], 'resource_name': 'Workout Buddy (test)'}


def authorization_server():
    o = origin()
    return {'issuer': o, 'authorization_endpoint': o + '/oauth/authorize', 'token_endpoint': o + '/oauth/token',
            'registration_endpoint': o + '/oauth/register', 'response_types_supported': ['code'],
            'grant_types_supported': ['authorization_code', 'refresh_token'],
            'code_challenge_methods_supported': ['S256'], 'token_endpoint_auth_methods_supported': ['none'],
            'scopes_supported': [SCOPE, 'offline_access'], 'authorization_response_iss_parameter_supported': True}


def challenge(error=None):
    return 'Bearer resource_metadata="%s", scope="%s"%s' % (
        origin() + '/.well-known/oauth-protected-resource' + MCP_PATH, SCOPE, ', error="%s"' % error if error else '')


# ---------------------------------------------------------------------------------------------- registration
def register(meta):
    """(status, body). Open to any app, but only approved callbacks or loopback."""
    def err(e, d):
        return 400, {'error': e, 'error_description': d}
    if not isinstance(meta, dict):
        return err('invalid_client_metadata', 'Send the client metadata as a JSON object.')
    uris = meta.get('redirect_uris')
    # Gemini can register both callback types for production, sandbox and test together.
    if not isinstance(uris, list) or not 1 <= len(uris) <= 6:
        return err('invalid_redirect_uri', 'redirect_uris must list 1 to 6 addresses.')
    if any(not redirect_ok(u) for u in uris):
        return err('invalid_redirect_uri', 'Use an approved coach callback or HTTP loopback on this computer.')
    grants = meta.get('grant_types')
    if grants is not None and (not isinstance(grants, list) or
                               any(g not in ('authorization_code', 'refresh_token') for g in grants)):
        return err('invalid_client_metadata', 'Only the authorization_code and refresh_token grants are supported.')
    name = clean(meta.get('client_name')) or 'An unnamed app'
    t = now()
    cid = sign({'typ': 'client', 'name': name, 'redirect_uris': uris, 'iat': t, 'exp': t + TTL_CLIENT})
    log('app registered: "%s" returning to %s' % (name[:60], ', '.join(sorted({host_of(u) for u in uris}))[:120]))
    return 201, {'client_id': cid, 'client_id_issued_at': t, 'client_name': name, 'redirect_uris': uris,
                 'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
                 'token_endpoint_auth_method': 'none'}


# ---------------------------------------------------------------------------------------------- authorize -> Google
def authorize(h, q):
    """Check the app's request, then send the browser to Google. Answers on h (the page's handler)."""
    title = 'Workout Buddy: connect'
    if q is None:
        return h._send(400, P.page(title, '<p>This sign-in request is not complete (a parameter is repeated). Go back '
                                          'to the app and connect again.</p>'))
    if over('authorize'):
        return h._send(429, P.page(title, '<p>Too many tries just now. Wait a minute.</p>'))
    client = verify(q.get('client_id'), 'client')
    if not client:
        return h._send(400, P.page(title, '<p>This app is not registered here, or its registration no longer works. '
                                          'Connect it again from the app.</p>'))
    redirect = q.get('redirect_uri')
    if not redirect and len(client['redirect_uris']) == 1:
        redirect = client['redirect_uris'][0]
    if not redirect or not redirect_ok(redirect) or not redirect_registered(client['redirect_uris'], redirect):
        return h._send(400, P.page(title, '<p>The address this app asked to go back to is not one it registered.</p>'))
    state = q.get('state')

    def fail(e, d):     # every registered address is on a known host or loopback: errors go back to the app
        return h._send(302, '', with_params(redirect, {'error': e, 'error_description': d, 'state': state,
                                                       'iss': origin()}))
    if q.get('response_type') != 'code':
        return fail('unsupported_response_type', 'Only response_type=code is supported.')
    ch = q.get('code_challenge') or ''
    if q.get('code_challenge_method') != 'S256' or not CHALLENGE.match(ch):
        return fail('invalid_request', 'PKCE with code_challenge_method=S256 is required.')
    res = q.get('resource')
    if res and res.rstrip('/') != mcp_url():
        return fail('invalid_target', 'This server only issues tokens for %s.' % mcp_url())
    g = P.client()
    if not g:
        return h._send(503, P.page(title, P.NOT_SET))
    gstate = secrets.token_urlsafe(24)
    t = now()
    with _lock:
        for k in [k for k, v in _states.items() if v['until'] < t]:
            del _states[k]
        _states[gstate] = {'cid': client_hash(q['client_id']), 'name': client['name'], 'redirect_uri': redirect,
                           'challenge': ch, 'state': state, 'until': t + TTL_STATE}
    log('sign-in sent to Google: "%s" returning to %s' % (client['name'][:60], host_of(redirect)[:80]))
    h._send(302, '', P.G_AUTH + '?' + urllib.parse.urlencode({
        'client_id': g['client_id'], 'redirect_uri': P.PUBLIC + '/google/callback', 'response_type': 'code',
        'scope': GOOGLE_SCOPE, 'prompt': 'select_account', 'state': gstate}))


def owns(state):
    """Is this Google state a connector sign-in's (kept apart from the invitation page's)?"""
    with _lock:
        return bool(state) and state in _states


def google_back(h, q):
    """Google came back to /google/callback with a connector sign-in's state. Answers on h."""
    title = 'Workout Buddy: connect'
    with _lock:
        r = _states.pop(q.get('state', ''), None)
    if not r or r['until'] < now():
        return h._send(400, P.page(title, '<p>That sign-in took too long or was not started here. Go back to the app '
                                          'and connect again.</p>'))

    def to_app(params):
        return h._send(302, '', with_params(r['redirect_uri'], dict(params, state=r['state'], iss=origin())))
    if 'code' not in q:
        log('nothing allowed at Google: "%s"' % r['name'][:60])
        return to_app({'error': 'access_denied', 'error_description': 'The sign-in with Google was not completed.'})
    g = P.client()
    st, out = P.http('POST', P.G_TOKEN, form={'client_id': g['client_id'], 'client_secret': g['client_secret'],
                                              'code': q['code'], 'redirect_uri': P.PUBLIC + '/google/callback',
                                              'grant_type': 'authorization_code'})
    who = P.id_claims(out.get('id_token', ''))
    if st != 200 or not who.get('sub'):
        log('Google did not complete a sign-in for "%s" (HTTP %d)' % (r['name'][:60], st))
        return h._send(502, P.page(title, '<p>Google did not complete the sign-in. Go back to the app and connect '
                                          'again.</p>'))
    sub = who['sub']
    acct = account(sub)
    if not acct:
        log('refused, not joined: %s for "%s"' % (P.masked(who.get('email')), r['name'][:60]))
        back = with_params(r['redirect_uri'], {'error': 'access_denied', 'error_description':
                           'This Google account has not joined the test.', 'state': r['state'], 'iss': origin()})
        return h._send(403, P.page('Not joined', '<p>This Google account has not joined the test.</p><p class="n">'
                                   'Only people who signed in with an invitation link can connect. '
                                   '<a href="%s">Back to the app</a></p>' % html.escape(back)))
    t = now()
    conn = secrets.token_urlsafe(9)

    def put(rs):
        for k in [k for k, x in rs.items() if not x.get('tokens') and not x.get('ended') and x['made'] + UNUSED_DROP < t]:
            del rs[k]
        rs[conn] = {'app': r['name'], 'host': host_of(r['redirect_uri']), 'sub': sub, 'made': t, 'last_used': None,
                    'ended': None, 'cid': r['cid'], 'refresh': None, 'tokens': False}
    change(put)
    code = sign({'typ': 'code', 'cid': r['cid'], 'conn': conn, 'redirect_uri': r['redirect_uri'],
                 'challenge': r['challenge'], 'resource': mcp_url(), 'jti': secrets.token_urlsafe(9), 'iat': t,
                 'exp': t + TTL_CODE})
    log('signed in through Google: %s for "%s"' % (P.masked(acct.get('email')), r['name'][:60]))
    return to_app({'code': code})


# ---------------------------------------------------------------------------------------------- tokens
def _first_use(jti, exp):
    with _lock:
        t = now()
        for k in [k for k, e in _used.items() if e <= t]:
            del _used[k]
        if jti in _used:
            return False
        _used[jti] = exp
        return True


def _issue(conn, cid, rs, prev=None):
    t = now()
    r = rs[conn]
    jti = secrets.token_urlsafe(12)
    r['refresh'], r['tokens'], r['last_used'] = jti, True, stamp(t)
    access = sign({'typ': 'access', 'aud': mcp_url(), 'conn': conn, 'cid': cid, 'scope': SCOPE, 'iat': t,
                   'exp': t + TTL_ACCESS})
    refresh = sign({'typ': 'refresh', 'aud': mcp_url(), 'conn': conn, 'cid': cid, 'jti': jti, 'iat': t,
                    'exp': r['made'] + TTL_GRANT})
    return {'access_token': access, 'token_type': 'Bearer', 'expires_in': TTL_ACCESS, 'refresh_token': refresh,
            'scope': SCOPE}


def token(p):
    """p: the token request's parameters. (status, body)."""
    def err(e, d, status=400):
        return status, {'error': e, 'error_description': d}
    gt = p.get('grant_type')
    cid_given = p.get('client_id')
    if gt == 'authorization_code':
        if not verify(cid_given, 'client'):
            return err('invalid_client', 'Unknown client. Register again.', 401)
        c = verify(p.get('code'), 'code')
        if not c:
            return err('invalid_grant', 'The code is not valid or has expired.')
        if c['cid'] != client_hash(cid_given):
            return err('invalid_grant', 'The code was issued to another client.')
        if p.get('redirect_uri') != c['redirect_uri']:
            return err('invalid_grant', 'redirect_uri does not match the one the code was issued for.')
        if not pkce_ok(p.get('code_verifier'), c['challenge']):
            return err('invalid_grant', 'The code_verifier does not match.')
        res = p.get('resource')
        if (res and res.rstrip('/') != c['resource']) or c['resource'] != mcp_url():
            return err('invalid_target', 'resource does not match.')
        if not _first_use(c['jti'], c['exp']):
            return err('invalid_grant', 'The code has already been used.')

        def give(rs):
            if not live(rs.get(c['conn'])) or rs[c['conn']].get('tokens'):
                return None
            return _issue(c['conn'], c['cid'], rs)
        out = change(give)
        if not out:
            return err('invalid_grant', 'This connection has ended. Connect again from the app.')
        log('token given: "%s"' % rows().get(c['conn'], {}).get('app', '?')[:60])
        return 200, out
    if gt == 'refresh_token':
        r = verify(p.get('refresh_token'), 'refresh')
        if not r:
            return err('invalid_grant', 'The refresh token is not valid or has expired.')
        if cid_given and (not verify(cid_given, 'client') or client_hash(cid_given) != r['cid']):
            return err('invalid_grant', 'The refresh token was issued to another client.')
        if r['aud'] != mcp_url():
            return err('invalid_grant', 'The refresh token was issued for another server.')
        res = p.get('resource')
        if res and res.rstrip('/') != r['aud']:
            return err('invalid_target', 'resource does not match.')

        def renew(rs):
            row = rs.get(r['conn'])
            if not live(row) or not account(row.get('sub')):
                return 'ended'
            if row.get('refresh') != r['jti']:
                return 'old'
            return _issue(r['conn'], r['cid'], rs)
        out = change(renew)
        if out == 'ended':
            return err('invalid_grant', 'This connection has ended. Connect again from the app.')
        if out == 'old':
            return err('invalid_grant', 'This refresh token has already been used. Connect again from the app.')
        log('renewed: "%s"' % rows().get(r['conn'], {}).get('app', '?')[:60])
        return 200, out
    if not gt:
        return err('invalid_request', 'grant_type is required.')
    return err('unsupported_grant_type', 'Only authorization_code and refresh_token are supported.')


def bearer(authorization):
    """(connection id, its row) if the header carries a valid access token of a live connection whose Google account
    is still kept here; else None."""
    m = re.fullmatch(r'Bearer ([A-Za-z0-9_.-]+)', (authorization or '').strip())
    if not m:
        return None
    t = verify(m.group(1), 'access')
    if not t or t.get('aud') != mcp_url():
        return None
    row = rows().get(t['conn'])
    if not live(row) or not account(row.get('sub')):
        return None
    if row.get('last_used') != stamp():
        def mark(rs):
            if rs.get(t['conn']):
                rs[t['conn']]['last_used'] = stamp()
        change(mark)
    return t['conn'], row


# ---------------------------------------------------------------------------------------------- the two tools
TOOLS = [
    {'name': 'whoami', 'title': 'Who is signed in',
     'description': ('Check this connection first. Compare the masked account and app code (when available) with Today '
                     'before reading workouts or saving anything. Takes nothing.'),
     'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
     'annotations': {'readOnlyHint': True, 'openWorldHint': False}},
    {'name': 'add_test_note', 'title': 'Add a test note',
     'description': ('Appends one row to the Notes tab of the signed-in person\'s test sheet: the date and time, and '
                     'the text (up to %d characters; longer is cut). Says which row it wrote.' % NOTE_MAX),
     'inputSchema': {'type': 'object', 'properties': {'text': {'type': 'string', 'maxLength': NOTE_MAX,
                                                               'description': 'The note, up to %d characters.' % NOTE_MAX}},
                     'required': ['text'], 'additionalProperties': False},
     'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'openWorldHint': False}},
]


def _key_for(row):
    acct = account(row.get('sub'))
    if not acct:
        return None, None
    return acct, P.renew(acct)


def whoami(row, conn=None):
    acct = account(row.get('sub'))
    if not acct:
        return 'This connection\'s Google account is no longer in the test.', True
    who = P.masked(acct.get('email'))
    if conn == 'call-as':
        return 'Signed in as %s through Google. No coach app selected.' % who, False
    if conn:
        # Hosted setup can identify the grant without opening the person's sheet.
        return 'Signed in as %s through Google. App code %s.' % (who, app_id(conn)[-4:]), False
    tok = P.renew(acct)
    if not tok:
        return 'Signed in as %s through Google, but the key to your sheet no longer works.' % who, True
    st, out = P.http('GET', P.G_SHEETS + '/v4/spreadsheets/%s?fields=%s' % (
        urllib.parse.quote(acct['sheet'], safe=''), urllib.parse.quote('properties.title,sheets.properties.title')),
        bearer=tok)
    if st != 200:
        return 'Signed in as %s through Google, but your sheet could not be read (HTTP %d).' % (who, st), True
    title = (out.get('properties') or {}).get('title', '?')
    tabs = [(s.get('properties') or {}).get('title', '?') for s in out.get('sheets') or []]
    return 'Signed in as %s through Google. Your sheet: %s; its tabs: %s.' % (who, title, ', '.join(tabs)), False


def add_test_note(row, args):
    text = clean(args.get('text') if isinstance(args.get('text'), str) else '', 10000)
    if not text:
        return 'Give the note as "text": a sentence, up to %d characters.' % NOTE_MAX, True
    cut = len(text) > NOTE_MAX
    text = text[:NOTE_MAX]
    acct, tok = _key_for(row)
    if not acct:
        return 'This connection\'s Google account is no longer in the test.', True
    if not tok:
        return 'The key to your sheet no longer works, so nothing was written.', True
    import sheet as S
    heads = S.TABLES['Notes']['headers']
    line = [''] * len(heads)
    line[heads.index('Written')] = stamp()
    line[heads.index('Note')] = text
    st, out = P.http('POST', P.G_SHEETS + '/v4/spreadsheets/%s/values/%s:append?valueInputOption=RAW'
                     '&insertDataOption=INSERT_ROWS' % (urllib.parse.quote(acct['sheet'], safe=''),
                                                         urllib.parse.quote("'Notes'!A1", safe='')),
                     body={'values': [line]}, bearer=tok)
    if st != 200:
        return 'The note could not be written (HTTP %d).' % st, True
    m = re.search(r'![A-Z]+(\d+)', (out.get('updates') or {}).get('updatedRange', ''))
    where = 'row %s of the Notes tab' % m.group(1) if m else 'the Notes tab'
    return 'Wrote %s%s.' % (where, ' (the text was cut to %d characters)' % NOTE_MAX if cut else ''), False


def call_tool(name, args, conn, row):
    log('tool %s by "%s" for %s' % (name, clean(row.get('app'), 60), P.masked((account(row.get('sub')) or {}).get('email'))))
    tid = tester_of(row)
    if name == 'whoami':
        return whoami(row, conn if tid else None)
    if tid:
        if name in DC.NAMES:
            return DC.call(name, args, conn, row['sub'])
        return run_coach(tid, name, args, by=_apps.get(conn) or row.get('app'), sub=row.get('sub'), conn=conn)
    return add_test_note(row, args if isinstance(args, dict) else {})


# ---------------------------------------------------------------------------------------------- (stage B2) a tester's coach
_coach = {}                   # coach.py's tools, instructions and version (`coach.py tools`), read once
_apps = {}                    # connection id -> the app's own name from its initialize (for a note's "Written by")
APPS_MAX = 500


def tester_of(row):
    """The tester id of this connection's Google account, or None (then the two test tools)."""
    return T.for_sub(row.get('sub')) if row and row.get('sub') else None


def coach_tools(tid):
    """{tools, instructions, version, names} of coach.py, read once in a tester's environment; None if it cannot be."""
    with _lock:
        if _coach:
            return _coach
    try:
        rc, out, _err = R.run(tid, 'coach-tools', timeout=RUN_LIMIT, token=False, wrap=RUN_WRAP)
        d = json.loads(out.strip().splitlines()[-1])
        d['names'] = [t['name'] for t in d['tools']]
    except (R.Busy, ValueError, IndexError, KeyError, TypeError) as e:
        log('the coach\'s tools could not be read (%s)' % type(e).__name__)
        return None
    with _lock:
        _coach.update(d)
        return _coach


def tools_for(tid):
    c = coach_tools(tid)
    return None if c is None else c['tools'] + DC.TOOLS + [TOOLS[0]]


def paired_for(sub, setup_conn=None):
    """The tester's paired sticks as coach.py's stick_status wants them (COACH_PAIRED_STICKS): never a key."""
    import pairing as PR
    out = []
    for sid, r in sorted(PR.sticks().items(), key=lambda kv: kv[1].get('paired') or 0):
        if r.get('sub') != sub:
            continue
        item = dict(stick=sid, paired=r.get('paired'), last_seen=r.get('last_seen'), ended=r.get('ended'))
        if DC.active(r, sub):
            # No device commands, grants or app identifiers on routine log reads.
            report = r.get('device') or {}
            item['sync'] = {k: report[k] for k in ('at', 'pending_sets') if k in report}
        if setup_conn and DC.active(r, sub):
            report = r.get('device', {})
            cmd = dict(r.get('request') or {})
            DC.expire(cmd, now())
            item['setup'] = dict(app_code=app_id(setup_conn)[-4:],
                                 sync_access=bool(DC.grant(r, now()) or DC.permitted(r, setup_conn, 'sync_device')),
                                 busy=cmd.get('state') in DC.ACTIVE,
                                 **{k: report[k] for k in ('at', 'calibrated', 'pending_sets', 'plan_id', 'plan_rows') if k in report})
        out.append(item)
    return out


def run_coach(tid, name, args, by=None, sub=None, conn=None):
    """(text, is_error): `coach.py call NAME` in the tester's environment, its arguments as JSON on stdin, at most
    RUN_LIMIT seconds. What coach.py answers is answered unchanged."""
    c = T.read_config(tid)
    if not c or not c.get('SUB'):
        return 'This Google account has no tester folder.', True
    sub = sub if sub is not None else c['SUB']
    extra = {'COACH_PAIRED_STICKS': json.dumps(paired_for(sub, conn if name == 'setup_status' and conn != 'call-as' else None))}
    byname = clean(by, 60)
    t0 = time.time()
    try:
        rc, out, _err = R.run(tid, 'coach-call', [name] + (['--by', byname] if byname else []),
                              stdin=json.dumps(args if isinstance(args, dict) else {}), env=extra, timeout=RUN_LIMIT,
                              sub=sub, wrap=RUN_WRAP)
        if rc == 124:
            log('tool %s for tester %s: no answer in %d s' % (name, tid, RUN_LIMIT))
            return ('The sheet did not answer this time (no answer in %d seconds). Try again in a minute.'
                    % RUN_LIMIT), True
        out = json.loads(out.strip().splitlines()[-1])
        if not isinstance(out, dict) or not isinstance(out.get('text'), str):
            raise ValueError('not an answer')
        return out['text'], bool(out.get('isError'))
    except R.Busy:
        return BUSY, True
    except (OSError, ValueError, IndexError) as e:
        log('tool %s for tester %s: failed (%s, %d ms)' % (name, tid, type(e).__name__, (time.time() - t0) * 1000))
        return ('Something went wrong on the user\'s home server (%s). Try again; if it repeats, tell the user.'
                % type(e).__name__), True


def rpc_error(mid, code, message):
    return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': code, 'message': message}}


def handle_message(m, conn, row):
    """The answer to one JSON-RPC message, or None for a notification or a response (coach.py's is the model)."""
    if not isinstance(m, dict) or m.get('jsonrpc') != '2.0':
        return rpc_error(m.get('id') if isinstance(m, dict) else None, -32600, 'Invalid Request')
    method, mid = m.get('method'), m.get('id')
    if method is None or 'id' not in m:
        return None
    params = m.get('params') if isinstance(m.get('params'), dict) else {}
    ok = lambda result: {'jsonrpc': '2.0', 'id': mid, 'result': result}
    tid = tester_of(row) if method in ('initialize', 'tools/list', 'tools/call') else None
    coach = coach_tools(tid) if tid else None
    if tid and coach is None:
        return rpc_error(mid, -32603, 'The coach\'s tools could not be loaded just now. Try again in a minute.')
    if method == 'initialize':
        asked = params.get('protocolVersion')
        if tid:
            info = params.get('clientInfo') if isinstance(params.get('clientInfo'), dict) else {}
            name = clean(info.get('title') or info.get('name'), 60)
            with _lock:
                if len(_apps) >= APPS_MAX:
                    _apps.clear()
                if name:
                    _apps[conn] = name
        return ok({'protocolVersion': asked if asked in SUPPORTED else SUPPORTED[0],
                   'capabilities': {'tools': {'listChanged': False}},
                   'serverInfo': {'name': 'workout-buddy-test', 'title': 'Workout Buddy (test)', 'version': VERSION},
                   'instructions': ACCOUNT_GUIDE + coach['instructions'] + DEVICE_GUIDE if tid else INSTRUCTIONS})
    if method in ('ping', 'logging/setLevel'):
        return ok({})
    if method == 'tools/list':
        return ok({'tools': tools_for(tid) if tid else TOOLS})
    if method == 'tools/call':
        name = params.get('name')
        if name not in ((coach['names'] + DC.NAMES + ['whoami']) if tid else ('whoami', 'add_test_note')):
            return rpc_error(mid, -32602, 'Unknown tool: %s' % clean(name, 40))
        text, err = call_tool(name, params.get('arguments') or {}, conn, row)
        return ok({'content': [{'type': 'text', 'text': text}], 'isError': err})
    if method == 'resources/list':
        return ok({'resources': []})
    if method == 'resources/templates/list':
        return ok({'resourceTemplates': []})
    if method == 'prompts/list':
        return ok({'prompts': []})
    return rpc_error(mid, -32601, 'Method not found')


# ---------------------------------------------------------------------------------------------- HTTP
def _write(h, status, body=b'', headers=None, ctype=None):
    body = body.encode('utf-8') if isinstance(body, str) else body
    h.send_response(status)
    for k, v in (headers or {}).items():
        h.send_header(k, v)
    if ctype:
        h.send_header('Content-Type', ctype)
    h.send_header('Content-Length', str(len(body)))
    h.send_header('Cache-Control', 'no-store')
    h.send_header('X-Content-Type-Options', 'nosniff')
    h.send_header('X-Robots-Tag', 'noindex')
    h.end_headers()
    if h.command != 'HEAD':
        h.wfile.write(body)


def _json(h, status, obj, extra=None):
    _write(h, status, json.dumps(obj, ensure_ascii=False), dict(CORS, **(extra or {})), 'application/json')


def read_body(h, limit=BODY_MAX):
    """At most limit bytes, or None after answering (411/413/400)."""
    if 'chunked' in (h.headers.get('Transfer-Encoding') or '').lower():
        data = b''
        while True:
            try:
                n = int(h.rfile.readline(64).split(b';')[0].strip(), 16)
            except ValueError:
                _json(h, 400, {'error': 'invalid_request', 'error_description': 'Bad chunk.'})
                return None
            if n == 0:
                while h.rfile.readline(1024) not in (b'\r\n', b'\n', b''):
                    pass
                return data
            if n < 0 or len(data) + n > limit:
                _json(h, 413, {'error': 'invalid_request', 'error_description': 'Too large.'})
                return None
            data += h.rfile.read(n)
            h.rfile.readline(8)
    try:
        n = int(h.headers.get('Content-Length') or '0')
    except ValueError:
        n = -1
    if n < 0:
        _json(h, 411, {'error': 'invalid_request', 'error_description': 'Send a Content-Length.'})
        return None
    if n > limit:
        _json(h, 413, {'error': 'invalid_request', 'error_description': 'Too large.'})
        return None
    return h.rfile.read(n)


def _single(qs):
    out = {}
    for k, v in qs.items():
        if len(v) != 1:
            return None
        out[k] = v[0]
    return out


def serve(h):
    """Answer a connector address on the page's handler h. False: not a connector address."""
    path, _, query = h.path.partition('?')
    if path not in ROUTES:
        return False
    m = h.command
    if m == 'OPTIONS':
        if path == '/oauth/authorize':
            _write(h, 405, b'', {'Allow': 'GET'})
        else:
            _write(h, 204, b'', CORS)
        return True
    body = b''
    if m == 'POST' and path != MCP_PATH:
        body = read_body(h)
        if body is None:
            return True
    if path.startswith('/.well-known/'):
        if m not in ('GET', 'HEAD'):
            return _write(h, 405, b'', {'Allow': 'GET'}) or True
        if over('discovery'):
            return _json(h, 429, {'error': 'too_many_requests'}, {'Retry-After': '60'}) or True
        _json(h, 200, authorization_server() if path.endswith('authorization-server') else protected_resource())
        return True
    if path == '/oauth/authorize':
        if m not in ('GET', 'HEAD'):
            return _write(h, 405, b'', {'Allow': 'GET'}) or True
        authorize(h, _single(urllib.parse.parse_qs(query, keep_blank_values=True)))
        return True
    if path == '/oauth/register':
        if m != 'POST':
            return _write(h, 405, b'', {'Allow': 'POST'}) or True
        if over('register'):
            return _json(h, 429, {'error': 'too_many_requests', 'error_description': 'Wait a minute.'},
                         {'Retry-After': '60'}) or True
        try:
            meta = json.loads(body.decode('utf-8'))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return _json(h, 400, {'error': 'invalid_client_metadata', 'error_description': 'Send JSON.'}) or True
        st, out = register(meta)
        _json(h, st, out)
        return True
    if path == '/oauth/token':
        if m != 'POST':
            return _write(h, 405, b'', {'Allow': 'POST'}) or True
        if over('token'):
            return _json(h, 429, {'error': 'too_many_requests', 'error_description': 'Wait a minute.'},
                         {'Retry-After': '60'}) or True
        ct = (h.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        try:
            text = body.decode('utf-8')
            if ct == 'application/json':
                o = json.loads(text)
                p = {k: v for k, v in o.items() if isinstance(v, str)} if isinstance(o, dict) else {}
            else:
                p = _single(urllib.parse.parse_qs(text, keep_blank_values=True))
                if p is None:
                    return _json(h, 400, {'error': 'invalid_request', 'error_description': 'A parameter is repeated.'}) or True
        except (ValueError, UnicodeDecodeError, RecursionError):
            return _json(h, 400, {'error': 'invalid_request', 'error_description': 'Bad request body.'}) or True
        st, out = token(p)
        _json(h, st, out, {'Pragma': 'no-cache'})
        return True
    # /mcp
    if over('mcp'):
        h.close_connection = True
        return _json(h, 429, {'error': 'too_many_requests'}, {'Retry-After': '60'}) or True
    auth = h.headers.get('Authorization')
    b = bearer(auth)
    if not b:
        h.close_connection = True
        _json(h, 401, {'error': 'invalid_token', 'error_description': 'Sign in to use this connector.'},
              {'WWW-Authenticate': challenge('invalid_token' if auth else None)})
        return True
    if m != 'POST':
        return _write(h, 405, b'', dict(CORS, Allow='POST')) or True
    body = read_body(h, MCP_MAX)
    if body is None:
        h.close_connection = True
        return True
    try:
        msg = json.loads(body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return _json(h, 400, rpc_error(None, -32700, 'Parse error')) or True
    if isinstance(msg, list):
        if not msg or len(msg) > 20:
            return _json(h, 400, rpc_error(None, -32600, 'Invalid Request')) or True
        answers = [a for a in (handle_message(x, *b) for x in msg) if a is not None]
        return (_json(h, 200, answers) if answers else _write(h, 202, b'', CORS)) or True
    a = handle_message(msg, *b)
    if a is None:
        _write(h, 202, b'', CORS)
    else:
        _json(h, 200, a)
    return True


# ---------------------------------------------------------------------------------------------- commands
def cmd_connections():
    out = []
    for conn, r in sorted(rows().items(), key=lambda kv: kv[1].get('made', 0)):
        state = ('ended %s' % stamp(r['ended'])) if r.get('ended') else ('live' if live(r) else 'out of date')
        out.append('"%s" returning to %s  as %s  made %s  last used %s  %s' % (
            clean(r.get('app'), 60), clean(r.get('host'), 80), P.masked((account(r.get('sub')) or {}).get('email')),
            stamp(r.get('made', 0)), r.get('last_used') or 'never', state))
    print('\n'.join(out) or 'no connections')
    return out


def cmd_end_connections():
    def end_all(rs):
        n = 0
        for r in rs.values():
            if not r.get('ended'):
                r['ended'] = now()
                n += 1
        return n
    n = change(end_all)
    log('every connection ended by command: %d' % n)
    print('%d connections ended' % n)
    return n


def cmd_call_as(part, name, raw=''):
    """(stage B2) `call-as ACCOUNT-PART TOOL [JSON]`: the tool run exactly as a connection of that account would run it
    (call_tool: the same process, the same environment), its answer printed. 0, or 1 when the answer is an error."""
    hit = [a for a in P.accounts() if part and part.lower() in a.get('email', '').lower()]
    if len(hit) != 1:
        raise SystemExit('%d signed-in people match: name one' % len(hit))
    a = hit[0]
    tid = T.for_sub(a['sub'])
    if not tid:
        raise SystemExit('%s has no tester folder, so it has no coach tools here: nothing was run.'
                         % P.masked(a.get('email')))
    try:
        args = json.loads(raw) if raw.strip() else {}
    except ValueError:
        raise SystemExit('The arguments are not JSON: give one object, for example \'{"recording": "001"}\'.')
    if not isinstance(args, dict):
        raise SystemExit('The arguments must be one JSON object.')
    c = coach_tools(tid)
    if c is None:
        raise SystemExit('The coach\'s tools could not be read just now.')
    available = c['names'] + ['whoami', 'get_device_status', 'diagnose_device']
    if name not in available:
        raise SystemExit('Unknown tool: %s (the tools: %s)' % (clean(name, 40), ', '.join(available)))
    text, err = call_tool(name, args, 'call-as', {'sub': a['sub'], 'app': 'call-as'})
    print(text)
    if err:
        print('(the answer is marked as an error)', file=sys.stderr)
    return 1 if err else 0


def main(argv):
    if len(argv) >= 3 and argv[0] == 'call-as':
        return cmd_call_as(argv[1], argv[2], argv[3] if len(argv) > 3 else '')
    print(__doc__)
    return 1


# ---------------------------------------------------------------------------------------------- selftest (in-process)
if __name__ == '__main__':
    import signin_page     # noqa: F401  (binds itself in the imported copy of this module, and in tester, ...)
    import connector
    sys.exit(connector.main(sys.argv[1:]))
