"""One bounded request per pairing. A local window or an owner-granted routine permission.
All changes run under pairing.change, the same lock as revocation and re-pairing.
"""
import json
import re
import secrets

import connector as C
import pairing as PR
import releases as RL

ACTIVE = ('queued', 'received')
FRESH = 25
TTL = 90
QUEUE_TTL = 20 * 60  # allow a complete 15-minute sleep plus association and retries
ALERTS = ('wake_screen', 'show_message', 'find_device')
SCOPE = {**dict.fromkeys(ALERTS, 'alerts'), 'sync_device': 'sync', 'configure_device': 'settings',
         'set_wifi': 'network', 'set_bluetooth': 'network', 'scan_networks': 'network',
         'restart_wifi': 'network', 'start_wifi_setup': 'network'}
ID = re.compile('[0-9a-f]{16}')
STICK = {'type': 'string', 'pattern': '^[a-z0-9]{4,32}$'}
VERSION = {'type': 'string', 'pattern': '^[0-9]{8}-[0-9]{4}$'}


def tool(name, description, **fields):
    read = name in ('get_device_status', 'diagnose_device')
    if not read:
        fields = dict(stick=STICK, **fields)
        access = 'Requires Settings → Coach control'
        if name in ALERTS:
            access = 'Requires Alerts in Today and compatible firmware. Can wait for a timed wake'
        elif name in SCOPE:
            access += ' or ongoing ' + SCOPE[name] + ' permission in Today'
        description += ' Only on explicit user request. ' + access + '. Verify completion with get_device_status.'
    return dict(name=name, description=description,
                inputSchema=dict(type='object', properties=fields, required=list(fields), additionalProperties=False),
                annotations=dict(readOnlyHint=read, destructiveHint=name == 'update_firmware', openWorldHint=False))


TOOLS = [
    tool('get_device_status', 'Last reports from your paired sticks, ages in seconds, recent upload routes, last request and approved '
         'release. No report means unknown. Never assume a stick is online.'),
    tool('diagnose_device', 'Read the last report and get suggested checks for connectivity, power and sync.',
         stick=STICK),
    tool('wake_screen', 'Light the display without changing brightness. A sleeping stick checks on its next wake.'),
    tool('show_message', 'Show a short message for 12 seconds. Never send secrets or personal data.',
         message=dict(type='string', minLength=1, maxLength=48, pattern='^[ -~]+$')),
    tool('find_device', 'Light the screen and play two short beeps. Only when the user asks to locate the stick.'),
    tool('sync_device', 'Request a fresh plan and retry eligible uploads. Check pending sets separately.'),
    tool('configure_device', 'Set screen brightness from 1 to 5.', brightness=dict(type='integer', minimum=1, maximum=5)),
    tool('set_wifi', 'Turn Wi-Fi on, or temporarily off while a phone relay is linked. Wi-Fi returns '
         'within five minutes or earlier if the relay or temporary session ends.', enabled=dict(type='boolean')),
    tool('set_bluetooth', 'Start the Bluetooth phone relay, or stop it after confirming Wi-Fi works.',
         enabled=dict(type='boolean')),
    tool('scan_networks', 'Check the number of visible Wi-Fi access points and saved network matches. '
         'Names and passwords stay on the device.'),
    tool('start_wifi_setup', 'Open the Wi-Fi QR screen from the clock or Coach control. Scan it with the phone, '
         'choose a 2.4 GHz network and enter the password only there. Leave blank for open Wi-Fi. '
         'Reporting pauses until setup ends. Done means the screen opened. Check direct separately.'),
    tool('start_calibration', 'Open the guided calibration on the stick after a local confirmation. '
         'Success means the guide started. Check calibrated separately.'),
    tool('restart_wifi', 'Cycle Wi-Fi off for 15 seconds, then reconnect automatically.'),
    tool('update_firmware', 'Request a specific newer approved release. The stick requires local confirmation '
         'and restarts. Never install over a private trial.', version=VERSION),
]
NAMES = [t['name'] for t in TOOLS]


def active(row, sub):
    return row and row.get('sub') == sub and row.get('key') and not row.get('ended')


def offered(report):
    if report.get('build') == 'release':
        release = RL.offered()
        if release and release['flavour'] == 'release' and release['version'] > report['version']:
            return release['version']


def grant(row, now):
    report = row.get('device', {})
    age = now - report.get('at', 0)
    if 0 <= age < min(FRESH, report.get('seconds', 0)):
        return row.get('grant')


def expire(cmd, now):
    if cmd and cmd['state'] in ACTIVE and now >= cmd['expires']:
        cmd['state'] = 'expired' if cmd['state'] == 'queued' else 'unconfirmed'


def public(cmd):
    return {k: v for k, v in cmd.items() if k not in ('conn', 'grant', 'message')}


def permitted(row, conn, action):
    return (row.get('device', {}).get('background') == 1 and
            (action not in ALERTS or 'poll_s' in row['device']) and
            SCOPE.get(action) in row.get('permissions', {}).get(conn, []))


def change_access(sub, sid, conn, scopes):
    """Only the signed-in page can call this. Recheck both owners under the pairing lock."""
    def apply(rows):
        row = rows.get(sid)
        app = C.rows().get(conn)
        if not active(row, sub) or not C.live(app) or app.get('sub') != sub or not app.get('tokens'):
            return False
        permissions = row.setdefault('permissions', {})
        if scopes:
            permissions[conn] = sorted(scopes)
        else:
            permissions.pop(conn, None)
        cmd = row.get('request')
        if (cmd and cmd.get('background') and cmd['conn'] == conn and cmd['state'] in ACTIVE
                and not permitted(row, conn, cmd['action'])):
            cmd['state'] = 'cancelled' if cmd['state'] == 'queued' else 'unconfirmed'
            cmd.pop('message', None)
        return True
    return PR.change(apply)


def recent_uploads(row, now):
    """Bounded diagnostic history for this paired device only."""
    return [u for u in row.get('uploads', []) if 0 <= now - u['at'] < 86400][-40:]


def status(sid, row, now, conn):
    report = row.get('device', {})
    cmd = dict(row.get('request', {}))
    expire(cmd, now)
    return dict(stick=sid, app_code=C.app_id(conn)[-4:], permissions=row.get('permissions', {}).get(conn, []),
                last_seen=row.get('last_seen'), report=report or None, uploads=recent_uploads(row, now),
                report_age_s=now - report['at'] if report else None,
                control_open=bool(grant(row, now)), available_update=offered(report), request=public(cmd) or None)


def diagnose(device):
    report = device['report']
    if not report or device['report_age_s'] > 150:
        return ['No recent report. On battery, the radio may be asleep until the next 15-minute check. '
                'Press a button for immediate contact. Check the version and permissions in Today. '
                'For a venue login, try Settings → Gym sign-in. Otherwise use Phone relay in Today.']
    advice = []
    if report.get('direct') == 0 and report['wifi']:
        advice.append('Wi-Fi joined but direct service access is unverified. For a venue login use Settings → Gym sign-in.')
    if report['relay']:
        advice.append('A phone was linked. Keep Today open and awake for live Bluetooth transfers.')
    if report['pending_sets']:
        advice.append('Recordings are still on the stick. Leave it connected and recheck pending_sets. '
                      'Do not delete files or reinstall.')
    if not report['plugged'] and report['battery_pct'] <= 30:
        advice.append('Connect power before an update.')
    if not report['calibrated']:
        advice.append('No calibration saved. Offer the guided calibration on a steady table.')
    if device['request'] and device['request']['state'] in ('received', 'unconfirmed'):
        advice.append('Check the stick for a confirmation prompt or a restart before repeating the request.')
    return advice or ['No issue visible in the last report. Check stick_status for processing after upload.']


def call(name, args, conn, sub):
    if not isinstance(args, dict) or set(args) != set(TOOLS[NAMES.index(name)]['inputSchema']['required']):
        return 'Use exactly the fields listed for this tool.', True
    if name == 'get_device_status':
        return json.dumps({'devices': [status(sid, r, C.now(), conn) for sid, r in PR.sticks().items() if active(r, sub)]}), False
    sid = args['stick']
    if not isinstance(sid, str) or not re.fullmatch('[a-z0-9]{4,32}', sid):
        return 'Choose a stick from get_device_status.', True
    if name == 'diagnose_device':
        row = PR.sticks().get(sid)
        if not active(row, sub):
            return 'Choose a stick from get_device_status.', True
        device = status(sid, row, C.now(), conn)
        return json.dumps(dict(device=device, checks=diagnose(device))), False
    if name == 'show_message' and (not isinstance(args['message'], str) or
                                   not re.fullmatch('[ -~]{1,48}', args['message']) or not args['message'].strip()):
        return 'Use 1 to 48 printable ASCII characters, including a non-space character.', True
    if 'enabled' in args and type(args['enabled']) is not bool:
        return 'Choose true or false.', True
    if name == 'configure_device' and (type(args['brightness']) is not int or not 1 <= args['brightness'] <= 5):
        return 'Brightness must be an integer from 1 to 5.', True
    if name == 'update_firmware' and (not isinstance(args['version'], str) or not RL.VERSION.fullmatch(args['version'])):
        return 'Choose a version from get_device_status.', True

    def enqueue(rows):
        now = C.now()
        row = rows.get(sid)
        if not active(row, sub):
            return 'Choose a stick from get_device_status.', True
        local = grant(row, now)
        if name in ALERTS:
            if not permitted(row, conn, name):
                return 'Check firmware and enable Alerts for this app in Today → Stick → Coach permissions.', True
            local = None
        if name == 'start_wifi_setup' and not row.get('device', {}).get('background'):
            return 'Use Settings → Wi-Fi → Add a network on this firmware.', True
        if name not in SCOPE and not local:
            return 'Open Settings → Coach control and confirm on the stick.', True
        if not local and not permitted(row, conn, name):
            return 'Open Settings → Coach control or check this app’s ongoing permissions in Today.', True
        cmd = row.get('request')
        expire(cmd, now)
        if cmd and cmd['state'] in ACTIVE:
            return 'A request is still pending. Check get_device_status.', True
        if name == 'set_wifi' and not args['enabled'] and not row['device']['relay']:
            return 'Connect a phone relay before turning off Wi-Fi.', True
        if name == 'set_bluetooth' and not args['enabled'] and not row['device']['wifi']:
            return 'Connect to Wi-Fi before turning off Bluetooth.', True
        if name == 'update_firmware' and args['version'] != offered(row['device']):
            return 'That release is unavailable for this stick.', True
        cmd = dict(id=secrets.token_hex(8), action=name, state='queued', conn=conn, grant=local, queued_at=now,
                   expires=now + (TTL if local else QUEUE_TTL), **{k: v for k, v in args.items() if k != 'stick'})
        if not local:
            cmd['background'] = 1
        row['request'] = cmd
        return json.dumps(public(cmd)), False
    return PR.change(enqueue)


def validate(d):
    limits = dict(seconds=(0, 300), battery_pct=(-1, 100), plugged=(0, 1), free_bytes=(0, 8388608),
                  pending_sets=(0, 99999), rssi=(-128, 0), brightness=(1, 5), wifi=(0, 1), bluetooth=(0, 1),
                  relay=(0, 1), wifi_radio=(0, 1), calibrated=(0, 1), visible=(-1, 1000), saved_matches=(-1, 1000))
    if isinstance(d, dict) and 'background' in d:
        limits.update(background=(1, 1), direct=(0, 1))
        if 'poll_s' in d:
            limits.update(poll_s=(1, 120), timer_wake=(0, 1), standby_s=(0, 1800), screen_on=(0, 1))
    if isinstance(d, dict) and 'plan_id' in d:
        if not isinstance(d['plan_id'], str) or not re.fullmatch('(?:[a-f0-9]{8})?', d['plan_id']):
            return False
        if 'plan_rows' in d:
            limits['plan_rows'] = (64, 64)
        d = {k: v for k, v in d.items() if k != 'plan_id'}
    if not isinstance(d, dict) or set(d) != set(limits) | {'nonce', 'grant', 'version', 'build', 'ack', 'result'}:
        return False
    return (all(type(d[k]) is int and lo <= d[k] <= hi for k, (lo, hi) in limits.items())
            and all(isinstance(v, str) for k, v in d.items() if k not in limits)
            and ID.fullmatch(d['nonce']) and RL.VERSION.fullmatch(d['version'])
            and d['build'] in ('release', 'debug', 'mic-trial')
            and (ID.fullmatch(d['grant']) if d['seconds'] else d['grant'] == '')
            and ((d['ack'] == d['result'] == '') or
                 (ID.fullmatch(d['ack']) and d['result'] in ('received', 'done', 'failed', 'declined', 'busy'))))


def exchange(sid, signed, data):
    """Two steps before execution. Recheck authority before each delivery or retry."""
    def apply(rows):
        now = C.now()
        row = rows.get(sid)
        if not active(row, signed['sub']) or row['key'] != signed['key']:
            return None
        row['last_seen'] = now
        row['grant'] = data['grant']
        report = {k: v for k, v in data.items() if k not in ('grant', 'ack', 'result', 'nonce')}
        report['at'] = now
        row['device'] = report
        cmd = row.get('request')
        if not cmd:
            return {}
        if cmd['state'] in ('received', 'unconfirmed'):
            if cmd['action'] == 'update_firmware' and report['version'] == cmd['version'] and report['build'] == 'release':
                cmd['state'] = 'done'
            elif data['ack'] == cmd['id'] and data['result'] != 'received':
                if cmd['action'] != 'update_firmware' or data['result'] != 'done':
                    cmd['state'] = data['result']
            if cmd['state'] == 'done':
                cmd['completed_at'] = now
        expire(cmd, now)
        if cmd['state'] not in ACTIVE:
            cmd.pop('message', None)
            return {}
        connection = C.rows().get(cmd['conn'])
        allowed = (permitted(row, cmd['conn'], cmd['action']) if cmd.get('background')
                   else cmd['grant'] and cmd['grant'] == row['grant'])
        if not allowed or not C.live(connection) or connection.get('sub') != row['sub']:
            cmd['state'] = 'cancelled' if cmd['state'] == 'queued' else 'unconfirmed'
            cmd.pop('message', None)
            return {}
        if data['ack'] == cmd['id'] and data['result'] == 'received':
            cmd['state'] = 'received'
        cmd.setdefault('offered_at', now)
        # A sleeping stick can wait for twenty minutes. Once offered, the firmware's
        # short execution deadline applies to every retry of the same request.
        cmd['expires'] = min(cmd['expires'], now + TTL)
        reply = public(cmd)
        if cmd['action'] == 'show_message' and cmd['state'] == 'received':
            reply['message'] = cmd['message']
        if 'enabled' in reply:
            reply['enabled'] = int(reply['enabled'])
        if cmd['action'] == 'update_firmware':
            if offered(report) != cmd['version']:
                cmd['state'] = 'cancelled'
                return {}
            offer = RL.offer(sid, row['key'], report['version'])
            if not offer or offer['version'] != cmd['version']:
                return {}
            reply['offer'] = offer
        reply['ttl'] = cmd['expires'] - now
        return reply
    return PR.change(apply)
