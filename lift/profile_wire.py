#!/usr/bin/env python3


import datetime
import json
import struct
import sys
import zlib

FMT = struct.Struct('<4sBBHII40sbBBB7d32h4s')
assert FMT.size == 184
NAME_BYTES = 40


def learned_epoch(text):

    try:
        return int(datetime.datetime.strptime(str(text), '%Y-%m-%d %H:%M').timestamp())
    except (TypeError, ValueError):
        return 0


def encode(prof):
    """The profile dict (learn.py's JSON) -> 184 bytes. Raises ValueError for one that cannot travel."""
    name = (prof.get('name') or '').encode('utf-8')[:NAME_BYTES - 1]
    shape = prof['shape']
    if len(shape) != 32:
        raise ValueError('a profile has 32 shape points, this one %d' % len(shape))
    q = [int(round(float(x) * 1e4)) for x in shape]
    if any(abs(x) > 32767 for x in q):
        raise ValueError('shape out of range')
    li, pd = prof.get('lead_in') or {}, prof.get('put_down') or {}
    vals = [b'LPF1', 1, 1 if prof.get('use') else 0, FMT.size, learned_epoch(prof.get('learned_at')), 0,
            name.ljust(NAME_BYTES, b'\0'), int(prof['sign']), min(255, int(prof.get('n_sets', 1))),
            int(li.get('n', 0)), int(pd.get('n', 0)),
            float(prof['T']), float(prof['swing']['mid']), float(prof['range']['mid']), float(prof['spacing']['mid']),
            float(prof['fit_min']), float(li.get('gap', 0.0)), float(pd.get('gap', 0.0))] + q + [b'\0' * 4]
    raw = FMT.pack(*vals)
    vals[5] = zlib.crc32(raw) & 0xFFFFFFFF
    return FMT.pack(*vals)


def decode(data):
    """184 bytes -> a dict (for the stick's list and the tests), or None when they are not a sound profile."""
    if len(data) != FMT.size:
        return None
    v = list(FMT.unpack(data))
    if v[0] != b'LPF1' or v[1] != 1 or v[3] != FMT.size:
        return None
    chk = v[5]
    v[5] = 0
    if zlib.crc32(FMT.pack(*v)) & 0xFFFFFFFF != chk:
        return None
    return dict(name=v[6].split(b'\0')[0].decode('utf-8', 'replace'), use=bool(v[2] & 1), learned_at=v[4],
                sign=v[7], n_sets=v[8], lead_n=v[9], put_n=v[10], T=v[11], swing_mid=v[12], range_mid=v[13],
                spacing_mid=v[14], fit_min=v[15], lead_gap=v[16], put_gap=v[17], shape=[x / 1e4 for x in v[18:50]])


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    print(encode(json.load(open(sys.argv[1]))).hex())
