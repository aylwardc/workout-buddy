import numpy as np
import learn
import liftcal
import swing_review


def motion(path):
    _, rate, acc, _, result = learn.read_and_analyze(str(path))
    if result.get('fall'):
        raise ValueError('fall detected')
    p = learn.physics_of(result, acc)
    if result.get('cal'):
        acc = liftcal.apply(acc, result['cal'])
    k, step, fs = max(1, int(rate * learn.LOWPASS_S)), p['step'], p['fs']

    def smooth(v):
        return learn.box(learn.box(v, k), k)[::step]

    up = result['U']
    linear = smooth(acc - up * result['g0'])
    vertical = p['a']
    side = np.linalg.norm(linear - vertical[:, None] * up[::step], axis=1)
    vertical_speed = learn.leaky_sum(vertical, 1 / fs, learn.TAU_V)
    # Rotate the three gyro channels into their principal axes, strongest
    # first. Canonicalize polarity using the first sustained turn.
    g = smooth(result['gyr_c'])
    _, axes = np.linalg.eigh(g.T @ g)
    gyro = (g @ axes[:, ::-1]).T
    for channel in gyro:
        strong = np.flatnonzero(abs(channel) > .4 * np.max(abs(channel)))
        if len(strong) and channel[strong[0]] < 0:
            channel *= -1
    x = np.stack([p['s'] / .5, vertical / 3, vertical_speed / .5, side / 3,
                  *np.clip(gyro, -5, 5)])
    # Keep relative rotation as an optional signal. Any future model
    # can use the raw three rates even without a clean single-axis trace.
    swing = swing_review.trace(str(path.parent), path.stem, len(acc) / rate)
    angle = np.zeros(len(vertical))
    if swing:
        t, degrees = np.asarray(swing[0]).T
        angle = np.interp(np.arange(len(vertical)) / fs, t, degrees)
        angle /= max(1., np.percentile(angle, 95))
    velocity = np.gradient(learn.box(angle, 5)) * fs
    x = np.vstack((x, angle, np.clip(velocity, -3, 3))).astype('float32')
    if not np.isfinite(x).all():
        raise ValueError('invalid motion')
    return dict(x=x, fs=float(fs), swing=bool(swing), angle=p['angle'])
