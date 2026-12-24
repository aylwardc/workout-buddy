import json
import math
import struct

G = 9.80665
CAL = struct.Struct('<BB3h3h3hIhHB3s')   # stick/lift_cal.h CalRec, 32 bytes
assert CAL.size == 32


def unpack(b):
    """32 bytes (a header's offset 96, or the stick's kept record) -> a calibration dict, or None (all zero: a
    version-1 file, or a recording made before any calibration)."""
    if not b or len(b) < 32:
        return None
    v = CAL.unpack_from(bytes(b), 0)
    present, poses = v[0], v[1]
    if present != 1 or poses < 6:
        return None
    off_cmg, sc, gy = v[2:5], v[5:8], v[8:11]
    when, temp, left, rng = v[11], v[12], v[13], v[14]
    return dict(off_mg=[x / 100.0 for x in off_cmg], off_ms2=[x / 100.0 / 1000.0 * G for x in off_cmg],
                scale=[1 + x * 1e-5 for x in sc], gyr_dps=[x / 1000.0 for x in gy],
                gyr_rads=[math.radians(x / 1000.0) for x in gy], when=when,
                temp_c=None if temp == -32768 else temp / 100.0, leftover_mg=left / 100.0, poses=poses, range_g=rng,
                bytes=bytes(b[:32]).hex())


def pack(off_ms2, scale, gyr_dps, poses=6, when=0, temp_c=None, leftover_mg=0.0, range_g=16):
    """The stick's toRec(): the 32 bytes."""
    c = lambda x: max(-32768, min(32767, int(round(x))))
    return CAL.pack(1, poses, *[c(o / G * 1000 * 100) for o in off_ms2], *[c((s - 1) * 1e5) for s in scale],
                    *[c(g * 1000) for g in gyr_dps], when, -32768 if temp_c is None else c(temp_c * 100),
                    max(0, min(65535, int(round(leftover_mg * 100)))), range_g, b'\0\0\0')


def load(path):
    """A calibration.json saved by `stick.py lift cal` (the stick's GET /lift/cal "kept"), or 32 raw bytes."""
    data = open(path, 'rb').read()
    if len(data) == 32:
        return unpack(data)
    d = json.loads(data)
    d = d.get('kept', d)
    if d and d.get('bytes'):
        return unpack(bytes.fromhex(d['bytes']))
    raise SystemExit('%s holds no calibration.' % path)


def apply(acc, cal):
    """acc: n x 3 numpy array in m/s^2 as read -> corrected."""
    import numpy as np
    return (acc - np.array(cal['off_ms2'])) / np.array(cal['scale'])


def describe(cal):
    import datetime
    when = datetime.datetime.fromtimestamp(cal['when']).strftime('%Y-%m-%d %H:%M') if cal['when'] else 'clock not set'
    return ('made %s, offsets %s mg, scales %s %%, gyroscope bias %s deg/s, chip at %s C, %d poses, leftover %.2f mg' % (
        when, ' '.join('%+.1f' % x for x in cal['off_mg']), ' '.join('%+.3f' % ((s - 1) * 100) for s in cal['scale']),
        ' '.join('%+.3f' % x for x in cal['gyr_dps']), '?' if cal['temp_c'] is None else '%.1f' % cal['temp_c'],
        cal['poses'], cal['leftover_mg']))


def fit(poses):
    """A copy of the stick's fit (lift_cal.h fit(), the solving part only: no refusals). poses: list of mean
    acceleration triples in m/s^2 as read. Returns (offsets m/s^2, scales, largest leftover in mg)."""
    import numpy as np
    a = np.asarray(poses, float) / G
    o, s = np.zeros(3), np.ones(3)
    lam = 1e-6

    def res(o, s):
        c = (a - o) / s
        m = np.linalg.norm(c, axis=1)
        J = np.c_[-(c / s) / m[:, None], -(c * c / s) / m[:, None]]
        return m - 1, J

    for _ in range(100):
        r, J = res(o, s)
        q0 = r @ r
        A, b = J.T @ J, -J.T @ r
        stepped = False
        for _ in range(12):
            d = np.linalg.solve(A + lam * np.diag(np.where(np.diag(A) > 0, np.diag(A), 1)), b)
            o2, s2 = o + d[:3], np.maximum(s + d[3:], 0.5)
            r2, _ = res(o2, s2)
            if r2 @ r2 <= q0:
                o, s, lam, stepped = o2, s2, max(lam / 10, 1e-12), True
                break
            lam *= 10
        if not stepped or np.abs(d).max() < 1e-10:
            break
    r, _ = res(o, s)
    return o * G, s, float(np.abs(r).max() * 1000)
