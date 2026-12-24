import fcntl, hashlib, hmac, html, json, os, re, secrets, threading, time, urllib.parse
import phone_relay
import connector as C      # its small helpers (now, stamp, clean, read_body, _write, account)
import tester as T         # (stage C) a tester's time zone

P = None                    # the page's module (signin_page.py binds itself here)

ROUTES = ('/pair/start', '/pair', '/pair/google', '/pair/poll', '/stick/test')
ALPHABET = 'ABCDEFGHJKMNPQRSTVWXYZ23456789'
ID_ALPHABET = 'abcdefghjkmnpqrstvwxyz23456789'
GOOGLE_SCOPE = 'openid email'
TTL_PAIR = 600              # a pairing, start to the key given
WRONG_MAX = 5               # wrong proofs before a code ends
TIME_SLACK = 300            # a signed call's time against the server's
SEEN_FOR = 600              # a signature is remembered this long (a repeat is refused)
TEXT_MAX = 200
CAPS = {'start': 10, 'page': 60, 'google': 20, 'poll': 600, 'test': 120}   # a minute, from everyone
TITLE = 'Workout Buddy: pair a stick'

_lock = threading.RLock()
_pairs = {}                 # code -> {chip, proof (its sha256), until, wrong, sub, given}
_states = {}                # Google state -> (code, until)
_seen = {}                  # (stick id, signature) -> when seen
_hits = {}


# ---------------------------------------------------------------------------------------------- log, caps, files
def log(text):
    P._ready()
    p = P._path('pairing.log')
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


def change(fn):
    """Change sticks.json under a file lock (the service and a command may both write it), written whole."""
    P._ready()
    fd = os.open(P._path('sticks.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with _lock:
            rs = P.load(P._path('sticks.json'), {})
            rs = rs if isinstance(rs, dict) else {}
            out = fn(rs)
            P.keep(P._path('sticks.json'), rs)
            return out
    finally:
        os.close(fd)


def sticks():
    r = P.load(P._path('sticks.json'), {})
    return r if isinstance(r, dict) else {}


def chip4(chip):
    return '...' + str(chip or '????')[-4:]


def _digest(proof):
    return hashlib.sha256(proof.encode()).digest()


def _prune(t):
    for k in [k for k, p in _pairs.items() if p['until'] < t]:
        del _pairs[k]
    for k in [k for k, (_, until) in _states.items() if until < t]:
        del _states[k]
    for k in [k for k, s in _seen.items() if t - s > SEEN_FOR]:
        del _seen[k]


# ---------------------------------------------------------------------------------------------- JSON answers
def reply_headers(h, status, body):
    """(Stage C) X-Time and X-Reply-Sign for the answer to a signed call (set by signed()), else nothing."""
    r = getattr(h, '_wb_reply', None)
    if not r:
        return {}
    key, call_sig = r
    xt = str(C.now())
    msg = b'wb-reply\n' + call_sig.encode() + b'\n' + xt.encode() + b'\n' + str(int(status)).encode() + b'\n' + body
    return {'X-Time': xt, 'X-Reply-Sign': hmac.new(bytes.fromhex(key), msg, hashlib.sha256).hexdigest()}


def _json(h, status, obj):
    body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
    C._write(h, status, body, reply_headers(h, status, body) or None, 'application/json')


def _bin(h, status, body):
    """(Stage C) a binary answer to a signed call (a piece of an update), signed as _json's are."""
    C._write(h, status, body, reply_headers(h, status, body) or None, 'application/octet-stream')


def _body_json(h):
    """The request's JSON object, or None after answering."""
    raw = C.read_body(h)
    if raw is None:
        return None
    try:
        o = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        _json(h, 400, {'error': 'Send a JSON object.'})
        return None
    if not isinstance(o, dict):
        _json(h, 400, {'error': 'Send a JSON object.'})
        return None
    return o


def _hex(s, n):
    return isinstance(s, str) and re.fullmatch(r'[0-9a-fA-F]{%d}' % n, s) is not None


# ---------------------------------------------------------------------------------------------- the stick's calls
def start(h):
    o = _body_json(h)
    if o is None:
        return
    chip, proof = o.get('stick'), o.get('proof')
    if not _hex(chip, 12) or not _hex(proof, 64):
        return _json(h, 400, {'error': 'Send "stick" (12 hex) and "proof" (64 hex).'})
    if over('start'):
        return _json(h, 429, {'error': 'Too many pairings just now. Wait a minute.'})
    chip = chip.lower()
    tz = o.get('tz') if T.zone_ok(o.get('tz')) else None    # (stage C) a zone not held here is left out
    t = C.now()
    with _lock:
        _prune(t)
        for k in [k for k, p in _pairs.items() if p['chip'] == chip and not p['given']]:
            del _pairs[k]
            for s in [s for s, (c, _) in _states.items() if c == k]:
                del _states[s]
        code = ''.join(secrets.choice(ALPHABET) for _ in range(8))
        while code in _pairs:
            code = ''.join(secrets.choice(ALPHABET) for _ in range(8))
        _pairs[code] = {'chip': chip, 'proof': _digest(proof.lower()), 'until': t + TTL_PAIR, 'wrong': 0, 'sub': None,
                        'given': False, 'tz': tz, 'note': None}
    log('pairing started: chip %s%s' % (chip4(chip), ', zone %s' % tz if tz else ''))
    _json(h, 200, {'code': code, 'url': P.PUBLIC + '/pair?c=' + code, 'expires_in': TTL_PAIR})


def poll(h):
    o = _body_json(h)
    if o is None:
        return
    if over('poll'):
        return _json(h, 429, {'error': 'Too many tries just now. Wait a minute.'})
    code, proof = str(o.get('code') or '').upper(), o.get('proof')
    if not _hex(proof, 64):
        return _json(h, 400, {'error': 'Send "code" and "proof" (64 hex).'})
    t = C.now()
    with _lock:
        _prune(t)
        p = _pairs.get(code)
        if not p:
            return _json(h, 404, {'state': 'unknown'})
        if not hmac.compare_digest(p['proof'], _digest(proof.lower())):
            p['wrong'] += 1
            ended = p['wrong'] >= WRONG_MAX
            if ended:
                del _pairs[code]
            log('wrong proof for chip %s (%d)%s' % (chip4(p['chip']), p['wrong'], ', the code ended' if ended else ''))
            return _json(h, 403, {'state': 'refused', 'error': 'Wrong proof.'})
        if p['given']:
            return _json(h, 200, {'state': 'done'})
        if not p['sub']:
            return _json(h, 200, dict({'state': 'waiting'}, **({'note': p['note']} if p.get('note') else {})))
        acct = C.account(p['sub'])
        if not acct:
            del _pairs[code]
            return _json(h, 404, {'state': 'unknown'})
        key = secrets.token_hex(32)
        sub, chip, tz = p['sub'], p['chip'], p.get('tz')

        def put(rs):
            sid = ''.join(secrets.choice(ID_ALPHABET) for _ in range(10))
            while sid in rs:
                sid = ''.join(secrets.choice(ID_ALPHABET) for _ in range(10))
            old = []
            for k, r in rs.items():   # the same person pairing the same stick again: its earlier key ends
                if r.get('chip') == chip and r.get('sub') == sub and not r.get('ended'):
                    r['ended'], r['key'] = t, ''
                    old.append(k)
            rs[sid] = {'stick_id': sid, 'sub': sub, 'chip': chip, 'key': key, 'paired': t, 'last_seen': None,
                       'ended': None}
            if tz:
                rs[sid]['tz'] = tz
            return sid, old
        sid, old = change(put)
        p['given'] = True
    who = P.masked(acct.get('email'))
    tid = T.for_sub(sub) if tz else None
    if tid and T.set_tz(tid, tz):       # (stage C) the tester's jobs run in the zone of their phone
        log('zone %s kept for tester %s' % (tz, tid))
    log('paired: stick %s (chip %s) with %s, key given%s' % (sid, chip4(chip), who,
                                                              '; ended earlier %s' % ', '.join(old) if old else ''))
    _json(h, 200, {'state': 'paired', 'key': key, 'stick_id': sid, 'who': who})


def _sign_ok(key, msg, given):
    """The key as the 64 hex letters themselves, or as the 32 bytes they spell: the protocol says "with the key" and
    both readings are accepted (both come from the same secret)."""
    for k in (key.encode(), bytes.fromhex(key)):
        if hmac.compare_digest(hmac.new(k, msg, hashlib.sha256).hexdigest(), given):
            return True
    return False


def signed(h, what):
    """A paired stick's signed call (headers X-Stick, X-Time, X-Sign: hex HMAC-SHA256 with the stick's key over
    X-Time + "\\n" + `what`, the raw body or, for a GET, the path with its query): (stick id, its row), or None after
    answering 401 with a plain reason. Within TIME_SLACK of the server's clock; each signature works once."""
    sid = (h.headers.get('X-Stick') or '').strip()
    xt = (h.headers.get('X-Time') or '').strip()
    sig = (h.headers.get('X-Sign') or '').strip().lower()
    row = sticks().get(sid) if re.fullmatch(r'[a-z0-9]{4,32}', sid) else None
    if not row or row.get('ended') or not row.get('key'):
        log('refused: unknown stick %s' % C.clean(sid, 32))
        _json(h, 401, {'error': 'Unknown stick: pair it again.'})
        return None
    t = C.now()
    good = re.fullmatch(r'\d{1,12}', xt) and re.fullmatch(r'[0-9a-f]{64}', sig) and \
        _sign_ok(row['key'], xt.encode() + b'\n' + what, sig)
    if not re.fullmatch(r'\d{1,12}', xt) or abs(int(xt) - t) > TIME_SLACK:
        log('refused: time off, stick %s' % sid)
        if good:                         # (stage C) signed: the stick sets its clock from it and asks again
            h._wb_reply = (row['key'], sig)
        _json(h, 401, {'error': 'Time off: the stick\'s clock is more than %d seconds from the server\'s.' % TIME_SLACK})
        return None
    if not good:
        log('refused: bad signature, stick %s' % sid)
        _json(h, 401, {'error': 'Bad signature.'})
        return None
    with _lock:
        _prune(t)
        if (sid, sig) in _seen:
            log('refused: repeated, stick %s' % sid)
            _json(h, 401, {'error': 'Repeated: this signed call was already received.'})
            return None
        _seen[(sid, sig)] = t
    h._wb_reply = (row['key'], sig)      # (stage C) every answer to this call is signed for it
    return sid, row


def test(h):
    raw = C.read_body(h)
    if raw is None:
        return
    if over('test'):
        return _json(h, 429, {'error': 'Too many tries just now. Wait a minute.'})
    got = signed(h, raw)
    if got is None:
        return
    sid, row = got
    try:
        o = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        o = None
    text = C.clean(o.get('text') if isinstance(o, dict) and isinstance(o.get('text'), str) else '', 10000)[:TEXT_MAX]
    if not text:
        return _json(h, 400, {'error': 'Send {"text": "..."}, up to %d letters.' % TEXT_MAX})
    acct = C.account(row.get('sub'))
    if not acct:
        log('refused: account gone, stick %s' % sid)
        return _json(h, 401, {'error': 'This stick\'s account is no longer in the test.'})
    tok = P.renew(acct)
    if not tok:
        log('Google refused the key, stick %s' % sid)
        return _json(h, 502, {'error': 'Google did not accept the key to the sheet.'})
    import sheet as S
    heads = S.TABLES['Notes']['headers']
    line = [''] * len(heads)
    line[heads.index('Written')] = C.stamp()
    line[heads.index('Note')] = 'From a paired stick: ' + text
    st, out = P.http('POST', P.G_SHEETS + '/v4/spreadsheets/%s/values/%s:append?valueInputOption=RAW'
                     '&insertDataOption=INSERT_ROWS' % (urllib.parse.quote(acct['sheet'], safe=''),
                                                         urllib.parse.quote("'Notes'!A1", safe='')),
                     body={'values': [line]}, bearer=tok)
    if st != 200:
        log('Google did not write, stick %s (HTTP %d)' % (sid, st))
        return _json(h, 502, {'error': 'Google did not write the row (HTTP %d).' % st})
    where = C.clean((out.get('updates') or {}).get('updatedRange', ''), 80)

    def seen(rs):
        if rs.get(sid):
            rs[sid]['last_seen'] = C.now()
    change(seen)
    log('test written: stick %s for %s, %s' % (sid, P.masked(acct.get('email')), where or '?'))
    _json(h, 200, {'ok': True, 'row': where})


# ---------------------------------------------------------------------------------------------- the person's pages
def _live(code):
    """The pairing for this code, if it is live (call under _lock)."""
    _prune(C.now())
    return _pairs.get(code)


UNKNOWN = ('<p>This pairing code is unknown or out of date.</p><p class="n">Codes last 10 minutes. Start again on the '
           'stick: it shows a new code.</p>')


def finish_page(who=None):
    # A callback selects an account. Only the stick knows it kept the key.
    # Someone reopening the QR link has not proved their identity.
    intro = '<p>You chose %s.</p>' % html.escape(who) if who else ''
    coach = phone_relay.COACH_HTML.replace('__ORIGIN__', html.escape(C.origin()))
    return P.page('Check your stick', intro +
                  '<p>Wait for <b>Paired as</b> on the stick. Check the account before continuing.</p>'
                  '<style>.btn{font:inherit;min-height:44px;padding:.6em 1em;border:1px solid var(--line);'
                  'border-radius:10px;cursor:pointer}.pri{background:var(--acc);color:var(--acc-ink);font-weight:650}'
                  'output{display:block}summary{cursor:pointer;padding:.65em 0;color:var(--acc)}'
                  '.copy-text{white-space:pre-line;user-select:all;-webkit-user-select:all}</style>' + coach +
                  '<p><a href="/today?setup=1">Check the account and app code in Today</a></p>'
                  '<p class="n">Keep passwords and pairing codes out of chat. '
                  'If pairing expires, use Settings → Pair.</p>'
                  '<script>' + phone_relay.COPY_JS + '</script>')


def pair_page(h, q):
    if over('page'):
        return h._send(429, P.page(TITLE, '<p>Too many tries just now. Wait a minute.</p>'))
    code = str(q.get('c') or '').upper()
    with _lock:
        p = _live(code)
        chip, given, sub = (p['chip'], p['given'], p['sub']) if p else ('', False, None)
    if not p:
        return h._send(404, P.page(TITLE, UNKNOWN))
    if given or sub:
        return h._send(200, finish_page())
    h._send(200, P.page('Pair this stick', (
        '<p>Check the stick name ends in <b>%s</b>.</p>'
        '<p>Choose the Google account you used to join Workout Buddy.</p>'
        '<p><a class="b" href="/pair/google?c=%s">Sign in with Google</a></p>'
        '<p class="n">Only your email address is asked for. The stick will write to your test sheet only.</p>')
        % (html.escape(chip[-4:].upper()), urllib.parse.quote(code))))


def to_google(h, q):
    if over('google'):
        return h._send(429, P.page(TITLE, '<p>Too many tries just now. Wait a minute.</p>'))
    code = str(q.get('c') or '').upper()
    g = P.client()
    t = C.now()
    with _lock:
        p = _live(code)
        if not p:
            return h._send(404, P.page(TITLE, UNKNOWN))
        if p['given'] or p['sub']:
            return h._send(200, finish_page())
        if not g:
            return h._send(503, P.page(TITLE, P.NOT_SET))
        gstate = secrets.token_urlsafe(24)
        _states[gstate] = (code, min(t + C.TTL_STATE, p['until']))
        p['note'] = None                 # a new try at Google: the stick's note about the last one goes
    log('pairing sent to Google: chip %s' % chip4(p['chip']))
    h._send(302, '', P.G_AUTH + '?' + urllib.parse.urlencode({
        'client_id': g['client_id'], 'redirect_uri': P.PUBLIC + '/google/callback', 'response_type': 'code',
        'scope': GOOGLE_SCOPE, 'prompt': 'select_account', 'state': gstate}))


def owns(state):
    """Is this Google state a pairing's (kept apart from the invitation page's and the connector's)?"""
    with _lock:
        return bool(state) and state in _states


def google_back(h, q):
    """Google came back to /google/callback with a pairing's state. Answers on h."""
    with _lock:
        code, until = _states.pop(q.get('state', ''), ('', 0))
    if not code or until < C.now():
        return h._send(400, P.page(TITLE, '<p>That sign-in took too long or was not started here. Scan the code on '
                                          'the stick again.</p>'))
    if 'code' not in q:
        log('nothing allowed at Google for a pairing')
        return h._send(200, P.page(TITLE, '<p>Nothing was allowed at Google, so the stick was not paired. Scan the '
                                          'code on the stick again if you change your mind.</p>'))
    g = P.client()
    st, out = P.http('POST', P.G_TOKEN, form={'client_id': g['client_id'], 'client_secret': g['client_secret'],
                                              'code': q['code'], 'redirect_uri': P.PUBLIC + '/google/callback',
                                              'grant_type': 'authorization_code'})
    who = P.id_claims(out.get('id_token', ''))
    if st != 200 or not who.get('sub'):
        log('Google did not complete a pairing sign-in (HTTP %d)' % st)
        return h._send(502, P.page(TITLE, '<p>Google did not complete the sign-in. Scan the code on the stick '
                                          'again.</p>'))
    sub = who['sub']
    acct = C.account(sub)
    if not acct:
        log('pairing refused, not joined: %s' % P.masked(who.get('email')))
        with _lock:                      # (stage C) the stick says so: "That Google account is not invited"
            p = _live(code)
            if p and not p['sub']:
                p['note'] = 'not_invited'
        return h._send(403, P.page('Not joined', '<p>This Google account has not joined the test.</p><p class="n">'
                                   'Only people who signed in with an invitation link can pair a stick. If you have '
                                   'another Google account that joined, scan the code on the stick again and choose '
                                   'that one.</p>'))
    with _lock:
        p = _live(code)
        if not p:
            return h._send(404, P.page(TITLE, UNKNOWN))
        if p['sub'] and p['sub'] != sub:
            return h._send(409, P.page(TITLE, '<p>This stick is being paired with another account.</p>'))
        p['sub'] = sub
        chip = p['chip']
    log('pairing tied: chip %s to %s' % (chip4(chip), P.masked(acct.get('email'))))
    h._send(200, finish_page(P.masked(acct.get('email'))))


# ---------------------------------------------------------------------------------------------- HTTP
def serve(h):
    """Answer a pairing address on the page's handler h. False: not one of ours."""
    h._wb_reply = None                   # (stage C) a kept connection's handler: nothing of an earlier call's
    path, _, query = h.path.partition('?')
    if path not in ROUTES:
        return False
    m = h.command
    page = path in ('/pair', '/pair/google')
    if m not in (('GET',) if page else ('POST',)):
        C._write(h, 405, b'', {'Allow': 'GET' if page else 'POST'})
        return True
    if page:
        q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        (pair_page if path == '/pair' else to_google)(h, q)
    else:
        {'/pair/start': start, '/pair/poll': poll, '/stick/test': test}[path](h)
    return True


# ---------------------------------------------------------------------------------------------- commands
def end_for_sub(sub):
    """Every live stick of this account ends (the page's `forget`). Returns how many."""
    def end(rs):
        n = 0
        for r in rs.values():
            if r.get('sub') == sub and not r.get('ended'):
                r['ended'], r['key'] = C.now(), ''
                n += 1
        return n
    n = change(end)
    if n:
        log('%d stick(s) ended with their account' % n)
    return n


def cmd_sticks():
    out = []
    for sid, r in sorted(sticks().items(), key=lambda kv: kv[1].get('paired', 0)):
        out.append('%s  as %s  chip %s  paired %s  last seen %s  %s' % (
            sid, P.masked((C.account(r.get('sub')) or {}).get('email')), chip4(r.get('chip')), C.stamp(r.get('paired', 0)),
            C.stamp(r['last_seen']) if r.get('last_seen') else 'never',
            ('ended %s' % C.stamp(r['ended'])) if r.get('ended') else 'live'))
    print('\n'.join(out) or 'no sticks')
    return out


def cmd_forget_stick(which):
    def end(rs):
        hit = [k for k, r in rs.items() if not r.get('ended') and (which == 'all' or k == which)]
        for k in hit:
            rs[k]['ended'], rs[k]['key'] = C.now(), ''
        return hit
    hit = change(end)
    if hit:
        log('ended by command: %s' % ', '.join(hit))
    print('%d stick(s) ended' % len(hit))
    return len(hit)


# ---------------------------------------------------------------------------------------------- selftest (in-process)
