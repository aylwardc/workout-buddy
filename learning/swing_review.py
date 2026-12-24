"""A relative angle trace for reviewing a machine part that swings on one axis.

Use the gyro in the original recording. No rep count, inferred phases or
height corrections enter the curve. This is display only.
"""
import math
import os
import struct

import liftfiles


def trace(folder, rec, duration):
    try:
        with open(os.path.join(folder, rec + '.bin'), 'rb') as f:
            data = f.read()
        h = liftfiles.header(data)
    except (OSError, ValueError):
        return None
    rate = h['measured_hz'] or h['nominal_hz']
    scale = math.degrees(h['gyr_to_rads'])
    if (not 20 <= rate <= 2000 or not 0 < scale < 10 or duration < 3
            or abs(h['samples'] / rate - duration) > .1):
        return None

    # Average the raw angular velocities into ~50 ms bins. Require a quiet
    # first second to estimate the zero rate, without forcing the end to zero.
    step = round(rate / 20)
    offset = h['header_bytes']
    samples = struct.iter_unpack('<6xhhh', data[offset:offset + h['samples'] * 12])
    bins = []
    total = [0, 0, 0]
    for i, sample in enumerate(samples, 1):
        for j in range(3):
            total[j] += sample[j]
        if i % step == 0 or i == h['samples']:
            size = i % step or step
            bins.append((min(duration, i / rate), [s * scale / size for s in total]))
            total = [0, 0, 0]
    quiet = [v for t, v in bins if t <= 1]
    bias = [sum(axis) / len(quiet) for axis in zip(*quiet)]
    if any(abs(v[j] - bias[j]) > 1 for v in quiet for j in range(3)):
        return None
    rates = [[v[j] - bias[j] for j in range(3)] for _, v in bins]

    # For a hinge, all three gyro channels are multiples of one signal.
    # Project onto the direction correlated with the strongest channel.
    columns = list(zip(*rates))
    strongest = max(columns, key=lambda c: sum(x*x for x in c))
    axis = [sum(x*y for x, y in zip(c, strongest)) for c in columns]
    length = math.hypot(*axis)
    if not length:
        return None
    speed = [sum(x*y for x, y in zip(v, axis)) / length for v in rates]
    if sum(x*x for x in speed) < .90 * sum(x*x for v in rates for x in v):
        return None

    angle, last = 0., 0.
    points = [[0., 0.]]
    for (t, _), velocity in zip(bins, speed):
        angle += velocity * (t - last)
        if t > last:
            points.append([round(t, 3), round(angle, 2)])
        last = t
    points[-1][0] = duration
    # Ignore brief handling at the edges when estimating typical travel.
    span = sorted(abs(a) for _, a in points)[int(.95 * len(points))]
    if span < 5:
        return None
    sign = next(1 if a > 0 else -1 for _, a in points if abs(a) >= .5 * span)
    high, returns = False, 0
    active = []
    for p in points:
        p[1] *= sign
        if p[1] >= .4 * span:
            active.append(p[0])
        if p[1] >= .75 * span:
            high = True
        elif high and p[1] <= .25 * span:
            returns += 1
            high = False
    if returns < 2:
        return None
    # Only the initial view is cropped. Keep every point on the original clock.
    return points, [max(0, math.floor(active[0] - 3)), min(duration, math.ceil(active[-1] + 3))]
