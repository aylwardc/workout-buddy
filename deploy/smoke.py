#!/usr/bin/env python3
"""Unprivileged, loopback-only rehearsal. No existing service, host users or credentials."""
import argparse
import contextlib
import ctypes
import hashlib
import hmac
import http.client
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

HERE = Path(__file__).resolve().parent


def recording(google, fake_google, coach, tid, origin, code, signed):
    """Generate a labelled waveform, then exercise only the staged runtime."""
    generator = code / 'lift/replay/madeup.py'
    shutil.copyfile('madeup.py', generator)
    fake_google.ESP32 = str(code)
    # Keep all recordings on the same UTC date, even at midnight.
    start = (int(time.time()) // 600 - 1) * 600
    data, middle, last = [
        fake_google.madeup_recording(str(Path.cwd() / 'demo.bin'), 'Demo press', reps=4, weight=50,
                                     sets=3, set_no=i+1, seed=i+3, planned=5, start=start+offset)
        for i, offset in enumerate((0, 123, 160))]
    generator.unlink()
    receipt = signed('/stick/lift/up?n=7', data)
    assert receipt['sha256'] == hashlib.sha256(data).hexdigest() and not receipt['already']
    name = receipt['stored']
    path = '/replay/' + name + '.html'
    for _ in range(120):
        rows = google.shown('alpha').get('Sets', [])
        if any(name in row and origin + path in row for row in rows[1:]):
            break
        time.sleep(0.5)
    else:
        raise AssertionError('missing replay link in stub sheet')

    def set_row():
        table = google.shown('alpha')['Sets']
        assert len(table) == 2
        return dict(zip(*table))

    finish_jobs(coach.R)
    row = set_row()
    assert str(row['Reps']) == '5' and not row.get('Actual reps')
    _, error = coach.run_coach(tid, 'correct_set', {'recording': name, 'reps': 4}, by='Demo')
    assert not error, 'correction failed'
    for _ in range(120):
        row = set_row()
        if str(row.get('Actual reps')) == '4' and str(row['Reps']) == '4':
            break
        time.sleep(0.5)
    else:
        raise AssertionError('correction missing from the synthetic sheet')
    assert str(row['Planned reps']) == '5'
    recent, error = coach.run_coach(tid, 'start_chat', {}, by='Demo')
    assert not error and name in recent and 'said' in recent
    reps, error = coach.run_coach(tid, 'get_reps', {'recording': name}, by='Demo')
    assert not error and name in reps
    correction = dict(origin='rack', before='none', first='raise', after='rerack',
                      sides='together', source='confirmed')
    _, error = coach.run_coach(tid, 'correct_set', dict(recording=name, movement=correction), by='Demo')
    assert not error
    reps, error = coach.run_coach(tid, 'get_reps', {'recording': name}, by='Demo')
    assert not error and json.loads(reps)['movement']['movement'] == correction
    recent, error = coach.run_coach(tid, 'start_chat', {}, by='Demo')
    assert not error and json.loads(recent)['movement_defaults'][0]['movement']['origin'] == 'floor'
    print('PASS recording correction preserves the future default')
    assert name not in str(google.shown('bravo'))
    sync_check(coach, tid, signed, name, middle, last)
    return path


def sync_check(coach, tid, signed, name, middle, last):
    """A delayed second set must not turn the first-to-third interval into rest."""
    def read(tool, **args):
        result, error = coach.run_coach(tid, tool, args, by='Demo')
        assert not error, tool
        return json.loads(result)

    def report(pending):
        state = dict(grant='', nonce=secrets.token_hex(8), seconds=0, battery_pct=80, plugged=0,
                     free_bytes=800000, pending_sets=pending, wifi_radio=1, relay=0, calibrated=1,
                     visible=-1, saved_matches=-1, rssi=-60, brightness=2, wifi=1, bluetooth=0,
                     version=time.strftime('%Y%m%d-%H%M', time.gmtime()), build='release', ack='', result='')
        signed('/stick/control', json.dumps(state).encode())

    def visible(count):
        # The upload receipt can arrive before the server schedules analysis.
        for _ in range(90):
            view = read('get_sets')
            if len(view['sets']) == count and view['sync']['state'] != 'pending':
                return view
            time.sleep(.5)
        raise AssertionError('log did not settle')

    before = read('get_sets')
    only, = before['sets']
    assert only['Coach evidence']['count_source'] == 'the user said it'
    assert only['Coach evidence']['reps'] == 4
    assert read('get_reps', recording=name)['coach_evidence'] == only['Coach evidence']
    report(0)
    c = signed('/stick/lift/up?n=9', last)['stored']
    partial = visible(2)
    assert partial['sync']['latest_visible'] == c and 'missing' in partial['sync']['warning']
    tail = partial['sets'][-1]
    assert tail['Rest before (s)'] == '' and 'Recording gap (s)' not in tail
    assert 'missing' in tail['Sync warning']
    b = signed('/stick/lift/up?n=8', middle)['stored']
    visible(3)
    report(1)
    waiting = read('get_sets')
    assert waiting['sync']['state'] == 'pending'
    assert all('Recording gap (s)' not in row for row in waiting['sets'])
    retry = signed('/stick/lift/up?n=8', middle)
    assert retry['already'] and retry['stored'] == b
    report(0)
    final = visible(3)
    assert final['sync']['rest_verified'] is False
    assert [r['Recording'] for r in final['sets']] == [name, b, c]
    assert final['sets'][0]['Coach evidence']['reps'] == 4
    assert all(r['Rest before (s)'] == '' for r in final['sets'])
    chat = read('start_chat')
    assert chat['sync']['latest_visible'] == chat['latest_evidence']['recording'] == c
    group, = chat['exercises'][0]['recent']
    assert [r['rec'] for r in group['sets']] == [name, b, c]
    assert all('rest' not in r for r in group['sets'])
    assert 0 < group['sets'][-1]['gap_s'] == final['sets'][-1]['Recording gap (s)'] < 37
    print('PASS delayed upload, pending report, duplicate receipt, corrected count and visible gaps')
    check_history(read, coach.R, name, b, c, signed, middle)


def check_history(read, runner, first, prior, target, signed, middle):
    """The last two sets share the plan. A saved split on the middle one changes the comparison."""
    # Visible sheet rows can precede detached replay and analysis jobs.
    # Compare two reads only after those jobs have finished.
    finish_jobs(runner)
    ordinary = read('get_set_context', recording=target)
    assert 'explanation' not in ordinary and ordinary['rest_verified'] is False
    focused = read('get_set_context', recording=target, explain_recording=prior)
    assert focused.pop('explanation') == dict(status='included', position=1)
    assert focused == ordinary, [k for k in focused.keys() | ordinary.keys() if focused.get(k) != ordinary.get(k)]
    assert focused['earlier_same_load_and_reps'][0]['recording'] == prior
    assert focused['selected']['count_source'] == 'the plan (an assumption)'
    read('correct_set', recording=prior, reps='2+2')
    finish_jobs(runner)
    retry = signed('/stick/lift/up?n=8', middle)
    assert retry['already'] and retry['stored'] == prior
    finish_jobs(runner)
    saved = read('get_set_context', recording=prior, explain_recording=first)
    row = saved['selected']
    assert row['reps'] == 4 and row['count_source'] == 'the user said it'
    assert row['reported_runs'] == [2, 2] and 'recorded_blocks' not in row
    assert row['speed_use'] == 'withheld' and 'displayed_speed_m_s' not in row
    assert saved['explanation']['reason'] == 'different or absent reported blocks'
    detail = read('get_reps', recording=prior)
    assert detail['reps'] == [] and detail['coach_evidence']['reported_runs'] == [2, 2]
    print('PASS compact history, explanation and reported blocks after a signed retry')


def finish_jobs(runner, timeout=120):
    """Drain the runner and any detached analysis or page jobs before snapshots."""
    assert runner.idle(limit=timeout)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if not pid:
            time.sleep(0.1)
    raise AssertionError('test jobs still running')


def exercise():
    # Linux PR_SET_CHILD_SUBREAPER, scoped to this disposable process. Some
    # sheet jobs start a fresh session and outlive the worker that spawned them.
    pr_set_child_subreaper = 36
    assert ctypes.CDLL(None).prctl(pr_set_child_subreaper, 1, 0, 0, 0) == 0
    # This process and all job code run from the disposable tree.
    base = Path.cwd()
    assert base == Path(os.environ['TESTERS_BASE']) == HERE and base.parent.parent == Path('/tmp')
    code = (base / 'code/current').resolve()
    sys.path.insert(0, str(code / 'stick-server/testers'))
    sys.path.append(str(base))
    import fake_google

    google = fake_google.FakeGoogle().start()
    os.environ.update(TESTERS_G_AUTH=google.base + '/auth', TESTERS_G_TOKEN=google.base + '/token',
                      TESTERS_G_SHEETS=google.base, TESTERS_G_REVOKE=google.base + '/revoke')
    import signin_page as page
    from signin_page import C, T, R
    assert Path(page.DIR) == base / 'service' and Path(T.t_dir()) == base / 't'
    assert not T.same_user() and Path(R.TESTER_RUN) == base / 'bin/tester-run'
    assert R._command('abcdef')[0] == ['/usr/bin/sudo', '-n', '-u', 'wb-abcdef', R.TESTER_RUN]
    assert page.PUBLIC == 'https://buddy.example.org' and page.PORT == 18109
    os.environ.update(TESTERS_SAME_USER='1', TESTERS_T_DIR=str(base / 't'))
    R.REPO_RUN = R.TESTER_RUN  # staged outside the install path, test mode only
    assert T.same_user() and R._command('abcdef')[0][1] == '-I'
    page._ready()
    server = ThreadingHTTPServer(('127.0.0.1', 0), page.H)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request(path, body=None, headers=None):
        conn = http.client.HTTPConnection(*server.server_address, timeout=60)
        try:
            conn.request('GET' if body is None else 'POST', path, body=body, headers=headers or {})
            res = conn.getresponse()
            return res.status, res.headers, res.read()
        finally:
            conn.close()

    def get(path, cookie=''):
        return request(path, headers={'Cookie': cookie} if cookie else {})

    def post(path, data):
        status, _, body = request(path, json.dumps(data), {'Content-Type': 'application/json'})
        assert status == 200, (path, status)
        return json.loads(body)

    def pair():
        proof = secrets.token_hex(32)
        offer = post('/pair/start', dict(stick=secrets.token_hex(6), proof=proof, tz='UTC'))
        code = offer['code']
        assert offer['url'] == page.PUBLIC + '/pair?c=' + code
        proof_data = dict(code=code, proof=proof)
        assert post('/pair/poll', proof_data)['state'] == 'waiting'
        status, headers, _ = get('/pair/google?c=' + code)
        assert status == 302 and headers['Location'].startswith(google.base + '/auth?')
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(headers['Location']).query)
        google.codes['pairdemo'] = {'sub': 'alpha', 'email': 'alpha@example.org'}
        assert get('/google/callback?code=pairdemo&state=' + query['state'][0])[0] == 200
        stick = post('/pair/poll', proof_data)
        assert stick['state'] == 'paired' and post('/pair/poll', proof_data)['state'] == 'done'
        return stick

    def signed(path, body=None):
        stamp = str(int(time.time()))
        msg = stamp.encode() + b'\n' + (path.encode() if body is None else body)
        signature = hmac.new(bytes.fromhex(stick['key']), msg, hashlib.sha256).hexdigest()
        status, headers, data = request(path, body, {'X-Stick': stick['stick_id'], 'X-Time': stamp,
                                                    'X-Sign': signature})
        assert status == 200 and headers.get('X-Reply-Sign'), (path, status)
        reply = b'\n'.join([b'wb-reply', signature.encode(), headers['X-Time'].encode(), b'200', data])
        expected = hmac.new(bytes.fromhex(stick['key']), reply, hashlib.sha256).hexdigest()
        assert hmac.compare_digest(expected, headers['X-Reply-Sign'])
        return json.loads(data)

    def login(sub):
        status, headers, _ = get('/signin?next=/today')
        assert status == 302 and headers['Location'].startswith(google.base + '/auth?')
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(headers['Location']).query)
        assert query['redirect_uri'] == [page.PUBLIC + '/google/callback']
        google.codes[sub] = {'sub': sub, 'email': sub + '@example.org'}
        return get('/google/callback?code=' + sub + '&state=' + query['state'][0],
                   headers['Set-Cookie'].split(';')[0])

    try:
        assert b'Invitation-only' in get('/')[2] and b'Example only' in get('/privacy')[2]
        assert b'Example only' in get('/terms')[2] and get('/mcp')[0] == 401
        assert json.loads(get('/.well-known/oauth-authorization-server')[2])['issuer'] == page.PUBLIC
        assert b'invitation link' in get('/google/start')[2]
        fresh = not T.testers()
        if fresh:
            assert get('/today')[0] == 404 and get('/install/')[0] == 404
            page.keep(page._path('google-web-client'), {'client_id': 'dummy', 'client_secret': 'dummy'})
            (base / 'service/pages-on').touch()
        assert get('/today')[0] == 302 and login('outsider')[0] == 403
        accounts = []
        for sub in ('alpha', 'bravo'):
            google.add_sheet(sub)
            google.refresh_ok.add(sub)
            if fresh:
                page.keep(page._path('accounts', sub + '.json'),
                          dict(sub=sub, email=sub + '@example.org', sheet=sub, refresh_token=sub))
                with contextlib.redirect_stdout(io.StringIO()):
                    T.new(sub + '@')
            tid = T.for_sub(sub)
            assert tid and T.read_config(tid)['SUB'] == sub
            status, headers, _ = login(sub)
            assert status == 302 and 'Secure' in headers['Set-Cookie']
            accounts.append((tid, headers['Set-Cookie'].split(';')[0]))
        (a, ca), (b, cb) = accounts
        assert a != b
        assert get('/install/')[0] == 302 and get('/install/manifest.json')[0] == 401
        assert get('/install/', ca)[0] == 503  # intentionally no kit in the unprivileged stage
        assert get('/install/../site.json', cb)[0] == 404
        if fresh:
            empty, error = C.run_coach(a, 'setup_status', {}, by='Demo')
            assert not error and 'pair' in empty and page.PUBLIC + '/install/' in empty
            stick = pair()
            # Exercise the connector -> runner -> Sheets API and the stick's fresh plan job.
            for tid, name in ((a, 'Demo press'), (b, 'Example press')):
                text, error = C.run_coach(tid, 'set_plan', {'rows': [
                    dict(exercise=name, weight_lb=50, sets=2, reps=5, limit_pct=20)]}, by='Demo')
                assert not error, 'coach write failed'
                saved = json.loads(text)
                assert next(iter(saved)) == 'movement_question'
                assert saved['movement_target'] == dict(exercise=name, variation='', field='first')
                rc, out, _ = R.run(tid, 'stick-plan', ['--via', 'public', '--fresh'])
                assert rc == 0 and name in out
            old = dict(exercise='Example press', sets=2, reps=5)
            new = dict(old, variation='floor')
            result, error = C.run_coach(b, 'set_plan', dict(rows=[old, new]), by='Demo')
            assert not error and json.loads(result)['movement_target']['variation'] == 'floor'
            setup = dict(origin='floor', before='once', first='raise', after='put_away',
                         sides='together', source='confirmed')
            text, error = C.run_coach(a, 'set_exercise', dict(exercise='Demo press', movement=setup), by='Demo')
            assert not error and json.loads(text)['movement']['movement'] == setup
            text, error = C.run_coach(a, 'set_plan', {'rows': [
                dict(exercise='Demo press', weight_lb=50, sets=2, reps=5, limit_pct=20)]}, by='Demo')
            assert not error and 'movement_question' not in json.loads(text)
            text, error = C.run_coach(b, 'get_exercises', {}, by='Demo')
            assert not error and not json.loads(text)['movement_defaults']
            print('PASS plan question, confirmed default and separate accounts')
            assert 'Demo press' in str(google.shown('alpha')['Plan'])
            assert 'Demo press' not in str(google.shown('bravo')['Plan'])
            plan = signed('/stick/lift/plan?rows=64&fresh=1')
            assert 'Demo press' in str(plan) and 'Example press' not in str(plan)
            print('PASS simulated pairing and signed plan read')
            assert b'Connected apps' in get('/today', ca)[2]
            assert R.run(a, 'coach-tools', env={'HOME': str(base)}, token=False)[0] == 3
            argv, env = R._command(a)
            mismatch = subprocess.run(argv, env=env, input=json.dumps(dict(id=b, job='coach-tools')),
                                      capture_output=True, text=True)
            assert mismatch.returncode == 3 and 'this user is not' in mismatch.stderr
            assert R.run(b, 'retry-uploads', ['--check'], token=False)[0] == 0
            assert T.public_base() == page.PUBLIC
            if os.environ.get('LIFT_PY'):
                replay = recording(google, fake_google, C, a, page.PUBLIC, code, signed)
                print('PASS signed upload, measurement, correction from five planned to four stated, fresh chat and replay URL')
            else:
                replay = '/replay/101.html'
                (base / 't' / a / 'replays/101.html').write_text('<html>alpha only</html>')
                print('Fixture replay only. Supply --lift-python for measurement and ingestion.')
            (base / 'path.txt').write_text(replay)
        finish_jobs(R)
        replay = (base / 'path.txt').read_text()
        if os.environ.get('LIFT_PY'):
            summary = base / 't' / a / 'replays' / Path(replay).with_suffix('.json').name
            result = json.loads(summary.read_text())
            assert str(result['labels']['actual']) == str(result['labels']['reps']) == '4'
            assert len(result['rep_speeds']) == 4
            assert summary.parent.stat().st_mode & 0o7777 == 0o700
            print('PASS private four-rep replay' + ('' if fresh else ' after restore'))
        status, _, body = get(replay, ca)
        assert status == 200 and (len(body) > 10000 if os.environ.get('LIFT_PY') else b'alpha only' in body)
        assert get(replay, cb)[0] == 404
        assert get(replay)[0] == 302
        print('PASS account routing, stub sign-in and replay isolation' +
              (', separate plans, Today, retry probe and runner refusals' if fresh else ' after restore'))
    finally:
        server.shutdown()
        server.server_close()
        finish_jobs(R)
        google.stop()


def snapshot(base):
    paths = [base / 'site.json']
    for name in ('service', 't', 'removed'):
        paths.extend([base / name, *(base / name).rglob('*')])
    return {p.relative_to(base): (p.stat().st_mode, p.stat().st_uid, p.stat().st_gid,
                                  hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None)
            for p in paths}


def main():
    sys.path.insert(0, str(HERE))
    import prepare
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lift-python', type=Path, help='absolute path to a Python with the pinned NumPy')
    args = parser.parse_args()
    if args.lift_python and (not args.lift_python.is_absolute() or not os.access(args.lift_python, os.X_OK)):
        parser.error('--lift-python must be an absolute path to an executable')
    cfg = json.loads((HERE / 'example.json').read_text())
    longest = 'https://' + 'a' * 44 + '.example.org'
    assert len(longest) == 64
    prepare.validate(dict(cfg, origin=longest))
    for key, value in [('origin', longest.replace('https://', 'https://x')), ('base', '/opt/../srv'), ('origin', 'http://example.org'),
                       ('origin', 'https://example.org/a'), ('port', 0), ('TESTERS_SAME_USER', '1')]:
        try:
            prepare.validate(dict(cfg, **{key: value}))
        except ValueError:
            continue
        raise AssertionError(f'accepted unsafe configuration field {key}')

    with tempfile.TemporaryDirectory(prefix='buddy-', dir='/tmp') as tmp:
        base = Path(tmp) / 'instance'
        prepare.render(cfg, base)
        shutil.copyfile(HERE / 'smoke.py', base / 'smoke.py')
        shutil.copyfile(HERE / 'state.sh', base / 'state.sh')
        shutil.copyfile(prepare.ROOT / 'stick-server/testers/fake_google.py', base / 'fake_google.py')
        env = dict(PATH='/usr/bin:/bin', LANG='C.UTF-8', TMPDIR=tmp)
        if args.lift_python:
            env['LIFT_PY'] = str(args.lift_python)
            shutil.copyfile(prepare.ROOT / 'lift/replay/madeup.py', base / 'madeup.py')
        unit = (base / 'workout-buddy.service').read_text()
        for line in unit.splitlines():
            if line.startswith('Environment='):
                key, value = line.removeprefix('Environment=').split('=', 1)
                env[key] = value.replace(cfg['base'], str(base))
        assert env['TESTERS_BASE'] == str(base) and 'TESTERS_SAME_USER' not in env
        assert (base / 'sudoers').read_text() == f'wbsvc ALL=(%wbtesters) NOPASSWD: {cfg["base"]}/bin/tester-run ""\n'
        assert f'TESTERS_PUBLIC={cfg["origin"]}' in (base / 'bin/wb').read_text()
        assert f"INSTALLED = '{cfg['base']}/bin/tester-run'" in (base / 'bin/tester-run').read_text()

        def run(*cmd, expected=0):
            proc = subprocess.run(cmd, env=env, cwd=base)
            assert proc.returncode == expected, f'unexpected exit {proc.returncode} for {cmd[0]}'

        def state(*args, **kwargs):
            run('/bin/bash', 'state.sh', *args, **kwargs)

        run('sha256sum', '-c', '--quiet', 'SHA256SUMS')
        (base / 'code').rename(base / 'v1')
        (base / 'code').mkdir()
        (base / 'v1').rename(base / 'code/v1')
        state('select', base, 'v1')
        (base / 'removed').mkdir(mode=0o700)
        (base / 'removed/dummy').write_text('synthetic')
        child = ('/usr/bin/python3', '-IB', '-c', 'import runpy; runpy.run_path("smoke.py")["exercise"]()')
        run(*child)
        before = snapshot(base)
        archive = Path(tmp) / 'backup.tar'
        state('backup', base, archive)
        state('backup', base, base / 'in-tree.tar', expected=1)
        assert archive.stat().st_mode & 0o077 == 0
        shutil.copytree(base / 'code/v1', base / 'code/v2')
        (base / 'code/v2/stick-server/testers/signin_page.py').write_text('raise SystemExit(42)\n')
        state('select', base, 'v2')
        run('/usr/bin/python3', '-IB', 'code/current/stick-server/testers/signin_page.py', expected=42)
        state('select', base, 'v1')
        state('select', base, '../v2', expected=2)
        assert os.readlink(base / 'code/current') == 'v1'
        (base / 'service/pages-on').unlink()
        restore = Path(tmp) / 'restored'
        state('restore', archive, restore)
        assert snapshot(restore) == before
        for name in ('service', 't', 'removed', 'site.json'):
            (base / name).rename(base / (name + '.old'))
            (restore / name).rename(base / name)
        run(*child)
        print('PASS private backup, restore with contents and modes, release rollback and restart')


if __name__ == '__main__':
    if os.geteuid() == 0 or not __debug__:
        raise SystemExit('Use an unprivileged user and enable assertions.')
    main()
