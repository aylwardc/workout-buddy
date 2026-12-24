import math
import struct

import numpy as np

RATE = 198.05
G = 9.80665
# Fictional imperfections for the simulator.
ACC_OFFSET = np.array([0.02, -0.03, 0.04])
ACC_SCALE = np.array([1.002, 0.998, 1.003])
ACC_NOISE = 0.013
GYR_NOISE = 0.0015
GYR_BIAS = np.array([0.001, -0.002, 0.003])
GYR_SCALE = 1.005
RADIUS = 0.03                                    # m from the bar's axis to the stick's chip
TILT = (math.radians(20), math.radians(35))      # the stick sits tilted on the bar


def rx(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def ry(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def press_set(reps=8, up_s=1.0, down_s=1.1, rom=0.53, top=0.0, bottom=0.0, pickup=1.20, clean=True, last_down_merged=False):
    """Pieces (seconds, rise m, roll rad, forward m): a pick-up from the floor (rolling the bar over if clean),
    reps up-then-down, a put-down. top/bottom: pauses at the top and bottom of each rep."""
    roll = math.radians(170) if clean else 0.0
    p = [(3.0, 0, 0, 0), (1.3, pickup, roll, 0.0), (1.0, 0, 0, 0)]
    for k in range(reps):
        p.append((up_s, rom, 0, 0.04))
        if top:
            p.append((top, 0, 0, 0))
        if last_down_merged and k == reps - 1:
            p.append((down_s + 1.5, -(rom + pickup), -roll, -0.04))
        else:
            p.append((down_s, -rom, 0, -0.04))
            if bottom:
                p.append((bottom, 0, 0, 0))
    if not last_down_merged:
        p.append((1.6, -pickup, -roll, 0.0))
    p.append((3.0, 0, 0, 0))
    return p


def squat_set(reps=6, down_s=1.5, up_s=1.0, rom=0.50, pause=0.0):
    """Down-then-up reps from a standing start held in the hands (no pick-up from the floor; a 3 s still
    start, as if from a rack)."""
    p = [(3.0, 0, 0, 0)]
    for k in range(reps):
        p += [(down_s, -rom, 0, 0.02), (up_s, rom, 0, -0.02)]
        if pause:
            p.append((pause, 0, 0, 0))
    p.append((3.0, 0, 0, 0))
    return p


STEADY_RAMP = 0.15   # share of a 'steady' move spent speeding up (and again slowing down) at each end


def steady(tau, f=STEADY_RAMP):


    u = np.clip(tau / f, 0, 1)
    w = np.clip((1 - tau) / f, 0, 1)
    # its integral, closed form per part: the ramps integrate the smoothstep (u^3 - u^4 / 2) * f
    up = f * (u ** 3 - u ** 4 / 2)
    total = 2 * f * 0.5 + (1 - 2 * f)
    mid = np.clip(tau - f, 0, 1 - 2 * f)
    down = np.where(tau > 1 - f, f * 0.5 - f * (w ** 3 - w ** 4 / 2), 0.0)
    return (up + mid + down) / total


def bench_set(reps=7, rom=0.42, down_s=0.9, up_s=1.3, unrack=0.05, walk=0.25, top=0.0, pause_at=None, pause=1.2):
    """v3.2: an incline bench press from a rack: 3 s on the hooks, the bar lifted off them by `unrack` and walked out over
    the chest (`walk`, sideways in the room), then down first: each rep a lowering to the chest and a press pushed at a
    very steady speed (no sway), touch-and-go at the chest; a breath of `pause` held at the top before rep `pause_at`;
    then walked back and set down on the hooks."""
    p = [(3.0, 0, 0, 0), (0.8, unrack, 0, 0), (0.8, 0, 0, walk), (0.5, 0, 0, 0)]
    for k in range(reps):
        if pause_at is not None and k == pause_at:
            p.append((pause, 0, 0, 0))
        p.append((down_s, -rom, 0, 0))
        p.append((up_s, rom, 0, 0, 'steady'))
        if top:
            p.append((top, 0, 0, 0))
    p += [(0.8, 0, 0, -walk), (0.6, -unrack, 0, 0), (3.0, 0, 0, 0)]
    return p


def setup_set(rom=0.45, first=0.45, wait=9.0, change=7.5, runs=(7, 7), down_s=1.4, up_s=1.2, bottom=0.3):
    """v3.2: a set whose bar is first lifted into position (from the floor to the hips, then into a Zercher hold), held
    while the lifter gets ready (`wait`), then runs of down-first reps with a longer pause between them (`change`: the
    other leg), then put back on the floor."""
    p = [(3.0, 0, 0, 0), (1.2, 0.50, 0, 0), (2.0, 0, 0, 0), (1.0, first, 0, 0), (wait, 0, 0, 0)]
    for q, nrun in enumerate(runs):
        if q:
            p.append((change, 0, 0, 0))
        for k in range(nrun):
            p += [(down_s, -rom, 0, 0.02), (up_s, rom, 0, -0.02)]
            if bottom:
                p.append((bottom, 0, 0, 0))
    p += [(2.0, -(0.50 + first), 0, 0), (3.0, 0, 0, 0)]
    return p


def truth(pieces):
    """The moves (rise in m, seconds, mean speed) in order, still pieces left out."""
    return [(p[1], p[0], abs(p[1]) / p[0]) for p in pieces if p[1]]


def make(path, pieces, seed=1, sway=0.3, faults=True, cal=None):

    rnd = np.random.default_rng(seed)
    total = sum(p[0] for p in pieces)
    sub = 8
    fine = 1.0 / (RATE * sub)
    t = np.arange(int(total / fine) + 1) * fine
    z = np.zeros_like(t)
    x = np.zeros_like(t)
    roll = np.zeros_like(t)
    t0, z0, x0, r0 = 0.0, 0.0, 0.0, 0.0
    env = np.zeros_like(t)                              # 1 in the middle of a move, 0 at its ends
    for piece in pieces:
        T, dz, dr, dx = piece[:4]
        m = (t >= t0) & (t < t0 + T)
        tau = (t[m] - t0) / T
        s = 10 * tau ** 3 - 15 * tau ** 4 + 6 * tau ** 5   # 0 -> 1, smooth: zero speed and acceleration at both ends
        if len(piece) > 4 and piece[4] == 'steady':
            s = steady(tau)
        z[m] = z0 + dz * s
        roll[m] = r0 + dr * s
        x[m] = x0 + dx * s
        if dz or dr:
            env[m] = np.sin(np.pi * tau) ** 2
        t0, z0, x0, r0 = t0 + T, z0 + dz, x0 + dx, r0 + dr
    z[t >= t0], x[t >= t0], roll[t >= t0] = z0, x0, r0
    # a little wobble of the bar's roll while it moves (the hands)
    roll = roll + env * 0.05 * np.sin(2 * np.pi * 0.8 * t) * sway / 0.3
    Q0 = rz(TILT[1]) @ ry(TILT[0])                       # the stick on the bar, before any roll
    # the chip's position: on the bar's axis plus RADIUS out along the stick's own z
    pos = np.zeros((len(t), 3))
    for i in range(len(t)):
        pos[i] = np.array([0.0, x[i], z[i]]) + rx(roll[i]) @ Q0 @ np.array([0, 0, RADIUS])
    accw = np.gradient(np.gradient(pos, fine, axis=0), fine, axis=0)
    w_roll = np.gradient(roll, fine)
    idx = (np.arange(int(total * RATE)) * sub).astype(int)
    rows = []
    for i in idx:
        Rm = rx(roll[i]) @ Q0                            # stick -> room
        f = Rm.T @ (accw[i] + np.array([0, 0, G]))
        w = Rm.T @ np.array([w_roll[i], 0, 0])
        if faults:
            f = f * ACC_SCALE + ACC_OFFSET
            w = w * GYR_SCALE + GYR_BIAS
        f = f + rnd.normal(0, ACC_NOISE, 3)
        w = w + rnd.normal(0, GYR_NOISE, 3)
        rows.append(np.r_[f, w])
    rows = np.array(rows)
    acc_lsb = 8 * G / 32768.0
    gyr_lsb = 2000 / 32768.0 * math.pi / 180
    q = np.c_[np.round(rows[:, :3] / acc_lsb), np.round(rows[:, 3:] / gyr_lsb)].clip(-32768, 32767).astype('<i2')
    n = len(q)
    head = struct.pack('<4sHH24sIIIIHHfffHHffbbhIIIBBBB32s', b'LFT1', 2 if cal else 1, 128, b'made up by synth.py', 0, n,
                       0, 0, 200, 0, RATE, 200.0, n / RATE, 8, 2000, acc_lsb, gyr_lsb, -1, -1, -32768, 0, 0, 0, 3, 1,
                       0xA9, 0xA9, cal or bytes(32))
    with open(path, 'wb') as f:
        f.write(head)
        f.write(q.tobytes())
    make.last = dict(t=t[idx], z=pos[idx, 2], vz=np.gradient(pos[:, 2], fine)[idx], az=accw[idx, 2], bar_z=z[idx])
    return n


# ---------------------------------------------------------------------------------------------------------------

#   ('hold', T)                         still
#   ('move', T, dz, v_end[, roll, dx])  from the current height and speed to dz higher and speed v_end, smooth (quintic,
#                                       no acceleration at either end)
#   ('impact', T, v_after)              the plates meet the floor: the speed goes from what it is to v_after in T
#                                       (a half-sine pulse; 6 ms from 0.6 m/s is a 16 g spike, which clips)
#   ('fly', v_up)                       a bounce: off the floor at v_up, back down on it under gravity
#   ('slip', T, ang)                    the stick turns ang radians round the bar on its magnet (the bar does not move)
#   ('roll', T, ang, R)                 the bar rolls ang radians along the floor on plates of radius R
# Every impact also starts the stick ringing on its magnet (a damped wobble of the chip against the bar, and a rocking

RING_A = 0.0015      # m: the chip's own wobble at an impact (25 Hz: 37 m/s^2 at first)
RING_F = 25.0
RING_TAU = 0.12      # s
ROCK_B = 0.04        # rad: the rocking about the bar (18 Hz: 4.5 rad/s at first)
ROCK_F = 18.0
LEAVE_ACC = 3.0


def _quintic(z0, v0, z1, v1, T, tau):
    """Height on 0..1 of a move from (z0, v0) to (z1, v1) in T with no acceleration at either end."""
    h00 = 1 - 10 * tau ** 3 + 15 * tau ** 4 - 6 * tau ** 5
    h10 = tau - 6 * tau ** 3 + 8 * tau ** 4 - 3 * tau ** 5
    h01 = 10 * tau ** 3 - 15 * tau ** 4 + 6 * tau ** 5
    h11 = -4 * tau ** 3 + 7 * tau ** 4 - 3 * tau ** 5
    return h00 * z0 + h10 * T * v0 + h01 * z1 + h11 * T * v1


def crash_profile(pieces, fine):
    """The bar's height, roll, forward position, the stick's own slip round the bar, and the impact times, on a fine
    time grid; and the truth for each lift (a 'move' up of more than 0.2 m): (start, end) times."""
    total = 0.0
    for p in pieces:
        if p[0] == 'fly':
            total += 2 * p[1] / G
        else:
            total += p[1]
    t = np.arange(int(total / fine) + 2) * fine
    z = np.zeros_like(t); roll = np.zeros_like(t); x = np.zeros_like(t); slip = np.zeros_like(t)
    t0, z0, v0, r0, x0, s0 = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    impacts, lifts = [], []
    for p in pieces:
        kind = p[0]
        T = 2 * p[1] / G if kind == 'fly' else p[1]
        m = (t >= t0) & (t < t0 + T)
        u = t[m] - t0
        tau = u / T
        sm = 10 * tau ** 3 - 15 * tau ** 4 + 6 * tau ** 5
        if kind == 'hold':
            z[m] = z0; v1 = 0.0
        elif kind == 'move':
            dz, v1 = p[2], p[3]
            dr = p[4] if len(p) > 4 else 0.0
            dx = p[5] if len(p) > 5 else 0.0
            # leaving the floor already moving (a rebound), the lifter is pulling: the move starts with LEAVE_ACC
            a0 = LEAVE_ACC if v0 > 0 else 0.0
            z[m] = _quintic(z0, v0, z0 + dz, v1, T, tau) + (0.5 * tau ** 2 - 1.5 * tau ** 3 + 1.5 * tau ** 4 - 0.5 * tau ** 5) * a0 * T ** 2
            roll[m] = r0 + dr * sm; x[m] = x0 + dx * sm
            if dz > 0.2:
                lifts.append((t0, t0 + T, v0))
            r0 += dr; x0 += dx
            z0 += dz
        elif kind == 'impact':
            v1 = p[2]
            dv = v1 - v0
            # speed v0 + dv (1 - cos(pi tau)) / 2, its height summed
            z[m] = z0 + v0 * u + dv / 2 * (u - T / math.pi * np.sin(math.pi * tau))
            z0 = z0 + v0 * T + dv / 2 * T
            impacts.append(t0)
        elif kind == 'fly':
            vu = p[1]
            z[m] = z0 + vu * u - G / 2 * u ** 2
            v1 = -vu
        elif kind == 'slip':
            z[m] = z0; v1 = 0.0
            slip[m] = s0 + p[2] * sm
            s0 += p[2]
            impacts.append(t0)
        elif kind == 'roll':
            z[m] = z0; v1 = 0.0
            ang, R = p[2], p[3]
            roll[m] = r0 + ang * sm; x[m] = x0 + ang * R * sm
            r0 += ang; x0 += ang * R
        if kind not in ('roll',):
            roll[m] = roll[m] if kind == 'move' else r0
            x[m] = x[m] if kind == 'move' else x0
        if kind != 'slip':
            slip[m] = s0
        v0 = v1
        t0 += T
    rest = t >= t0
    z[rest], roll[rest], x[rest], slip[rest] = z0, r0, x0, s0
    return t, z, roll, x, slip, impacts, lifts


def make_crash(path, pieces, seed=1, range_g=8, faults=True):
    """Like make(), for crash_profile pieces; the chip's readings are averaged over each reading's interval (the chip's
    own filter: an impact's area is kept, its peak is not) and then clipped at the range given (written in the header)."""
    rnd = np.random.default_rng(seed)
    sub = 8
    fine = 1.0 / (RATE * sub)
    t, z, roll, x, slip, impacts, lifts = crash_profile(pieces, fine)
    ring = np.zeros_like(t); rock = np.zeros_like(t)
    for ti in impacts:
        m = t >= ti
        u = t[m] - ti
        ring[m] += RING_A * np.exp(-u / RING_TAU) * np.sin(2 * math.pi * RING_F * u)
        rock[m] += ROCK_B * np.exp(-u / RING_TAU) * np.sin(2 * math.pi * ROCK_F * u)
    turn = roll + slip + rock                      # the stick's own angle round the bar
    Q0 = rz(TILT[1]) @ ry(TILT[0])
    pos = np.zeros((len(t), 3))
    for i in range(len(t)):
        pos[i] = np.array([0.0, x[i], z[i]]) + rx(turn[i]) @ Q0 @ np.array([0, 0, RADIUS + ring[i]])
    accw = np.gradient(np.gradient(pos, fine, axis=0), fine, axis=0)
    w_turn = np.gradient(turn, fine)
    n = int((t[-1] - fine) * RATE)
    rows = []
    for k in range(n):
        sl = slice(k * sub, (k + 1) * sub)
        i = k * sub
        Rm = rx(turn[i]) @ Q0
        # the chip samples faster than it reports, and its inner samples saturate at the range before they are
        # averaged into a reading: an impact's area is lost where its peak passed the range, though the reading itself
        # may stay under it (so the sum across a hard touch goes wrong, as on the real stick)
        fine_f = (Rm.T @ (accw[sl] + np.array([0, 0, G])).T).T
        f = np.clip(fine_f * (ACC_SCALE if faults else 1) + (ACC_OFFSET if faults else 0), -range_g * G, range_g * G).mean(0)
        f = (f - (ACC_OFFSET if faults else 0)) / (ACC_SCALE if faults else 1)
        w = Rm.T @ np.array([w_turn[sl].mean(), 0, 0])
        if faults:
            f = f * ACC_SCALE + ACC_OFFSET
            w = w * GYR_SCALE + GYR_BIAS
        f = f + rnd.normal(0, ACC_NOISE, 3)
        w = w + rnd.normal(0, GYR_NOISE, 3)
        rows.append(np.r_[f, w])
    rows = np.array(rows)
    acc_lsb = range_g * G / 32768.0
    gyr_lsb = 2000 / 32768.0 * math.pi / 180
    q = np.c_[np.round(rows[:, :3] / acc_lsb), np.round(rows[:, 3:] / gyr_lsb)].clip(-32768, 32767).astype('<i2')
    head = struct.pack('<4sHH24sIIIIHHfffHHffbbhIIIBBBB32s', b'LFT1', 1, 128, b'made up by synth.py', 0, n, 0, 0,
                       200, 0, RATE, 200.0, n / RATE, range_g, 2000, acc_lsb, gyr_lsb, -1, -1, -32768, 0, 0, 0, 3, 1,
                       0xA9, 0xA9, bytes(32))
    with open(path, 'wb') as f:
        f.write(head)
        f.write(q.tobytes())
    vz = np.gradient(z, fine)
    make_crash.last = dict(t=t, z=z, vz=vz, lifts=lifts, impacts=impacts,
                           clipped=int((np.abs(q[:, :3]) >= 32767 - 1).any(1).sum()))
    return n


def floor_set(reps=6, lift=0.60, up_s=0.8, down_s=1.0, arrive=0.6, bounce=None, leave=0.0, top=0.0, settle=0.0,
              imp=0.006, pickup=False, slip_at=None, roll_at=None, lifts=None, slip_t=0.15):
    """A set from the floor that meets the floor hard at the bottom of every rep.
    arrive: the speed the plates hit the floor with; bounce: a single bounce off the floor at this speed, landing again
    (then the bar settles); leave: the speed the bar leaves the floor with after the touch (a rebound plus the
    lifter's pull: touch-and-go); top: a hold at the top; settle: seconds lying on the floor before the next lift;
    pickup: a deadlift-style set (pick-up to standing, then down-first reps); slip_at / roll_at: after that rep's
    touch, the stick turns 2.4 rad round the bar in slip_t s (0.05 s clips the gyroscope) / the bar rolls 1.6 rad along the floor in 1.2 s."""
    p = [('hold', 3.0)]
    full = lift
    if pickup:
        p += [('move', 1.4, lift, 0.0), ('hold', 0.6)]
    for k in range(reps):
        lift = lifts[k] if lifts else full
        if pickup:
            p.append(('move', down_s, -(lifts[k - 1] if lifts and k else full), -arrive))
            p += _touch(arrive, bounce, leave, settle, imp)
            if slip_at == k:
                p.append(('slip', slip_t, 2.4))
            if roll_at == k:
                p.append(('roll', 1.2, 1.6, 0.225))
            p.append(('move', up_s, lift, 0.0))
            if top:
                p.append(('hold', top))
        else:
            if k:
                p += _touch(arrive, bounce, leave, settle, imp)
                if slip_at == k:
                    p.append(('slip', slip_t, 2.4))
                if roll_at == k:
                    p.append(('roll', 1.2, 1.6, 0.225))
            p.append(('move', up_s, lift, 0.0))
            if top:
                p.append(('hold', top))
            p.append(('move', down_s, -lift, -arrive))
    if pickup:
        p.append(('move', down_s * 1.3, -lift, -arrive * 0.5))   # the put-down from the last top
    p += [('impact', imp, 0.0), ('hold', 3.0)]
    return p


def _touch(arrive, bounce, leave, settle, imp):
    if bounce:
        out = [('impact', imp, bounce), ('fly', bounce), ('impact', imp, 0.0)]
    else:
        out = [('impact', imp, leave if not settle else 0.0)]
    if settle:
        out.append(('hold', settle))
    return out
