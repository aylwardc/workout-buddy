#!/usr/bin/env python3


import datetime
import hashlib
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
ESP32 = os.path.dirname(HERE)
LIFT_DIR = os.environ.get('LIFT_DIR', os.path.join(ESP32, 'lift'))

HEADER = struct.Struct('<4sHH24sIIIIHHfffHHffbbhIIIBBBB32s')   # LiftHeader, 128 bytes
FIELDS = ('magic version header_bytes build start_epoch samples lost patched nominal_hz reps measured_hz '
          'sensor_hz seconds acc_range_g gyr_range_dps acc_to_ms2 gyr_to_rads batt_start batt_stop temp_c100 '
          'marks worst_gap_us fit_resid_us stop_reason flags acc_conf gyr_conf reserved').split()
RESULT = struct.Struct('<4sHBBBBBBHHHHIBBBBB3s')   # LiftResult, 32 bytes (version 3; the last 7 bytes since maths 3)
ANSWER = struct.Struct('<4sHBBBBBBI')         # LiftAnswer, 16 bytes (version 5)
COUNTED_BY = {0: 'general maths', 1: 'not learned yet', 2: 'learned profile', 3: 'general maths (learned layer failed)',
              4: 'general maths (stick moved or fell)'}
CONFIDENCE = {0: '', 1: 'low', 2: 'medium', 3: 'high'}
LABEL = struct.Struct('<4sHBBBBBBHHII40s')     # LiftLabel, 64 bytes (version 4)
assert HEADER.size == 128 and RESULT.size == 32 and LABEL.size == 64 and ANSWER.size == 16
TRUST = {0: 'good', 1: 'rep count doubtful', 2: 'speeds doubtful', 3: 'the stick turned on the bar',
         4: 'the stick moved or fell', 255: 'not worked out'}
# the stick's own words for a doubt (its result screen), for the sheet's Note
TRUST_SHORT = {1: 'count doubtful', 2: 'speeds doubtful', 3: 'stick turned on bar', 4: 'Stick moved or fell',
               255: 'not counted on the stick'}


def header(data):
    if len(data) < 128 or data[:4] != b'LFT1':
        raise ValueError('not a Lift recording')
    h = dict(zip(FIELDS, HEADER.unpack_from(data, 0)))
    h['build'] = h['build'].split(b'\0')[0].decode(errors='replace')
    need = h['header_bytes'] + h['samples'] * 12 + h['marks'] * 12
    if h['header_bytes'] < 128 or len(data) < need:
        raise ValueError('cut short')
    return h


def head(path):


    try:
        with open(path, 'rb') as f:
            data = f.read(HEADER.size)
    except OSError:
        return None
    if len(data) < HEADER.size or data[:4] != b'LFT1':
        return None
    h = dict(zip(FIELDS, HEADER.unpack_from(data, 0)))
    h['build'] = h['build'].split(b'\0')[0].decode(errors='replace')
    return h


def result_offset(h):
    return h['header_bytes'] + h['samples'] * 12 + h['marks'] * 12


def result(data, h):
    """The stick's own result (version 3 and later) as a dict, or None."""
    if h['version'] < 3:
        return None
    o = result_offset(h)
    if len(data) < o + RESULT.size:
        return None
    v = RESULT.unpack_from(data, o)
    if v[0] != b'LRS1':
        return None
    return dict(worked_out=bool(v[13] & 1), maths=v[2], trust_code=v[3], trust=TRUST.get(v[3], '?'), reps=v[4],
                partials=v[5], limit=v[6], limit_rep=v[7], best=v[8] / 1000, last=v[9] / 1000, slowed=v[10] / 10,
                mean=v[11] / 1000, ms=v[12], fell=bool(v[13] & 2), turned=bool(v[13] & 4), cal=bool(v[13] & 8),
                counted_by_code=v[14] if v[2] >= 3 else 0, counted_by=COUNTED_BY.get(v[14] if v[2] >= 3 else 0, '?'),
                confidence=CONFIDENCE.get(v[15], '') if v[2] >= 3 else '', profile_sets=v[16] if v[2] >= 3 else 0,
                general_reps=v[17] if v[2] >= 3 else v[4], runs=[x for x in v[18]] if v[2] >= 3 and v[18][0] and v[18][1] else [])


def label(data, h):
    """The plan's label (version 4) as a dict, or None (no plan held when the set was done, or an older file)."""
    if h['version'] < 4:
        return None
    o = result_offset(h) + RESULT.size
    if len(data) < o + LABEL.size:
        return None
    v = LABEL.unpack_from(data, o)
    if v[0] != b'LLB1' or v[1] < LABEL.size:
        return None
    name = v[12].split(b'\0')[0].decode('utf-8', errors='replace').strip()
    return dict(from_plan=bool(v[2] & 1), limit_from_plan=bool(v[2] & 2), item=v[3], set_no=v[4], sets=v[5],
                reps=v[6], limit=v[7], weight=None if v[8] == 0xFFFF else v[8] / 10, plan_read=v[10],
                plan_id='%08x' % v[11], exercise=name)


def answer_offset(h):
    return result_offset(h) + RESULT.size + LABEL.size


def answer(data, h):
    """The answer block (version 5) as a dict, or None (no label, or an older file). reps None: not answered."""
    if h['version'] < 5:
        return None
    o = answer_offset(h)
    if len(data) < o + ANSWER.size:
        return None
    v = ANSWER.unpack_from(data, o)
    if v[0] != b'LAN1' or v[1] < ANSWER.size:
        return None
    return dict(reps=None if v[2] == 255 else v[2], how={0: '', 1: 'yes', 2: 'own number'}.get(v[3], '?'),
                source={1: 'on the stick'}.get(v[4], 'unknown'), asked=v[5], shown=v[6], at=v[8])


def answer_of(data):
    try:
        return answer(data, header(data))
    except ValueError:
        return None


def only_answer_differs(old, new):
    """True when two copies of a recording are the same but for the answer block (version 5, the same length)."""
    if len(old) != len(new) or old == new:
        return False
    try:
        h1, h2 = header(old), header(new)
    except ValueError:
        return False
    if h1['version'] < 5 or answer(old, h1) is None or answer(new, h2) is None:
        return False
    o = answer_offset(h1)
    return o == answer_offset(h2) and old[:o] == new[:o] and old[o + ANSWER.size:] == new[o + ANSWER.size:]


def read(data):
    """(header, result or None, label or None)."""
    h = header(data)
    return h, result(data, h), label(data, h)


def is_test(h):
    return bool(h['flags'] & 1)


def name_for(n, h):
    """NNN[-YYYYMMDD-HHMM], as door.py and stick.py name a recording (local time of its start)."""
    name = '%03d' % n
    if h['start_epoch']:
        name += datetime.datetime.fromtimestamp(h['start_epoch']).strftime('-%Y%m%d-%H%M')
    return name


def store(n, data, lift_dir=None, before_publish=None):
    """Writes NNN[-date-time].bin and .csv into the Lift folder exactly as door.py's lift_store (private). A file of
    that name with other bytes is never written over: the new one gets "-b" (then "-c" ...). Returns (name, already)."""
    lift_dir = lift_dir or LIFT_DIR
    h = header(data)
    os.makedirs(lift_dir, mode=0o700, exist_ok=True)
    name = name_for(n, h)
    base = os.path.join(lift_dir, name)
    for suffix in [''] + ['-' + c for c in 'bcdefgh']:
        path = base + suffix + '.bin'
        if not os.path.exists(path):
            break
        with open(path, 'rb') as f:
            old = f.read()
        if old == data:
            if before_publish:
                before_publish(name + suffix)
            return name + suffix, True
        if only_answer_differs(old, data):
            # A delayed route may still hold the pre-answer file. Never sign a
            # receipt for bytes we declined to store, or create a second set.
            prior, incoming = answer(old, h), answer(data, h)
            if prior['reps'] is not None and (incoming['reps'] is None or not prior['at']
                                             or incoming['at'] <= prior['at']):
                raise ValueError('older or unordered answer, saved recording unchanged')
            tmp = path + '.tmp'
            prev = os.umask(0o077)
            try:
                with open(tmp, 'wb') as f:
                    f.write(data)
                if before_publish:
                    before_publish(name + suffix)
                os.replace(tmp, path)
            finally:
                os.umask(prev)
            return name + suffix, False
    else:
        raise ValueError('too many files of that name')
    base += suffix
    o, cnt = h['header_bytes'], h['samples']
    rate = h['measured_hz'] or h['nominal_hz']
    a, g = h['acc_to_ms2'], h['gyr_to_rads']
    old = os.umask(0o077)
    try:
        with open(base + '.bin.tmp', 'wb') as f:
            f.write(data)
        with open(base + '.csv.tmp', 'w') as f:
            f.write('t,ax,ay,az,gx,gy,gz\n')
            for i, s in enumerate(struct.iter_unpack('<6h', data[o:o + cnt * 12])):
                f.write('%.5f,%.4f,%.4f,%.4f,%.5f,%.5f,%.5f\n' % (i / rate, s[0] * a, s[1] * a, s[2] * a,
                                                                 s[3] * g, s[4] * g, s[5] * g))
        os.replace(base + '.csv.tmp', base + '.csv')
        if before_publish:
            before_publish(name + suffix)
        os.replace(base + '.bin.tmp', base + '.bin')
    finally:
        os.umask(old)
    return name + suffix, False


def sha(data):
    return hashlib.sha256(data).hexdigest()


def label_words(lb):
    if not lb:
        return ''
    w = '' if lb['weight'] is None else ' %g lb' % lb['weight']
    return '%s%s, set %d of %d, plan %s reps, limit %s' % (
        lb['exercise'], w, lb['set_no'], lb['sets'], lb['reps'] or '-', ('%d%%' % lb['limit']) if lb['limit'] else 'Off')


def to_sheet(path):
    """Hands a stored recording to sheet.py in the background (its queue, then the sheet). Never waits, never fails
    the caller: whatever happens is in sheet.py's own log and `sheet.py status`."""
    import subprocess
    import sys
    import threading
    try:
        p = subprocess.Popen([sys.executable, os.path.join(HERE, 'sheet.py'), 'ingest', path], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        threading.Thread(target=p.wait, daemon=True).start()
    except OSError:
        pass


STORE_MAX = 3 * 1024 * 1024     # (B3) as server.py's post_lift and testers/front.py


def store_main(argv):


    import base64
    import binascii
    import json
    import sys
    try:
        n = int(argv[0]) if len(argv) == 1 and argv[0].isdigit() else -1
        if not 0 < n < 100000:
            raise ValueError('n is 1 to 99999')
        text = sys.stdin.read(STORE_MAX * 4 // 3 + 16)
        data = base64.b64decode(text.strip(), validate=True)
        if not data or len(data) > STORE_MAX:
            raise ValueError('too big' if data else 'empty')
        import uploads
        name, was = uploads.accept(n, data)
    except (ValueError, struct.error, binascii.Error) as e:
        print(json.dumps({'error': str(e)[:60]}))
        return 2
    except OSError as e:
        print(json.dumps({'error': 'could not write (%s)' % type(e).__name__}))
        return 2
    print(json.dumps({'stored': name, 'bytes': len(data), 'sha256': sha(data), 'already': was}))
    return 0


if __name__ == '__main__':
    import sys
    if sys.argv[1:2] == ['store']:
        sys.exit(store_main(sys.argv[2:]))
    print('python3 liftfiles.py store N   (the recording as base64 on stdin; see store_main)')
    sys.exit(1)
