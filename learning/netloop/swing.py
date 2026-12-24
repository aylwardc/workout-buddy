import numpy as np
import torch
from torch import nn

from . import both

VERSION = 1
FS = 20
MIN_SETS = 2
STEPS = 120


def features(points):
    t, angle = np.asarray(points).T
    # Keep the full time axis, normalize range across machine settings.
    a = np.interp(np.arange(0, t[-1], 1 / FS), t, angle)
    a /= max(1., np.percentile(a, 95))
    v = np.gradient(np.convolve(np.pad(a, 2, mode='edge'), np.ones(5)/5, 'valid')) * FS
    return np.stack([a, np.clip(v, -3., 3.)]).astype('float32')


def targets(x, count, end):
    """Find complete returns up to the reviewed finish, then verify the total.
    Omit stationary holds from the moving phases.
    """
    if (type(count) is not int or count < 1 or type(end) not in (float, int)
            or not 0 < end <= len(x[0])/FS):
        return None
    a, v = x
    turns = []
    high = False
    stop = round(end * FS)
    for i, angle in enumerate(a[:stop+1]):
        if not high and angle >= .75:
            high = True
        elif high and angle <= .25:
            turns.append(i)
            high = False
    if (len(turns) != count or high or not 0 <= stop-turns[-1] <= 2*FS
            or abs(a[min(stop, len(a)-1)]) > .25):
        return None
    y = np.zeros(len(a), dtype=np.int64)
    peaks = [old + int(np.argmax(a[old:back])) for old, back in zip([0] + turns, turns)]
    if not peaks[0]:
        return None
    starts = [old + int(np.argmin(a[old:peak])) for old, peak in zip([0] + turns, peaks)]
    # The last return ends at the review. Any subsequent handling is
    # background, even when it includes another large turn.
    for start, peak, low in zip(starts, peaks, starts[1:] + [stop]):
        y[start:peak][v[start:peak] > .12] = 1
        y[peak:low][v[peak:low] < -.12] = 2
        if min(np.sum(y[start:peak] == 1), np.sum(y[peak:low] == 2)) < FS/4:
            return None
    return y


def model():
    return nn.Sequential(nn.Conv1d(2, 12, 7, padding=3), nn.ReLU(),
                         nn.Conv1d(12, 12, 7, dilation=3, padding=9), nn.ReLU(),
                         nn.Conv1d(12, 3, 1))


def teach(examples):
    """Fit independent initializations with small variations in pace and range."""
    nets = []
    with torch.random.fork_rng(devices=[]):
        for seed in both.SEEDS:
            torch.manual_seed(seed)
            net = model()
            opt = torch.optim.Adam(net.parameters(), lr=.008)
            rng = np.random.default_rng(seed)
            for _ in range(STEPS):
                x, y = examples[rng.integers(len(examples))]
                pace = rng.uniform(.8, 1.25)
                idx = np.arange(0, len(y), pace).astype(int)
                xx = x[:, idx].copy() * rng.uniform(.9, 1.1)
                xx[1] *= pace
                xx += rng.normal(0, .015, xx.shape)
                logits = net(torch.from_numpy(xx)[None])
                loss = nn.functional.cross_entropy(logits, torch.from_numpy(y[idx])[None])
                opt.zero_grad()
                loss.backward()
                opt.step()
            nets.append(net.eval())
    return nets


def predict(nets, x):
    """Count paired outward and return phases from the ensemble probabilities."""
    with torch.no_grad():
        votes = [net(torch.from_numpy(x)[None]).softmax(1)[0].numpy() for net in nets]
    probs = np.mean(votes, axis=0)
    events = sorted((a, b, c) for c in (1, 2) for a, b in both.runs_of(probs, c, FS))
    count, outward = 0, False
    for start, end, phase in events:
        # A brief nudge at rest can resemble an outward/return pair. Require
        # each predicted half to reach the middle of the usual travel.
        angle = x[0, round(start * FS):round(end * FS)+1]
        if phase == 1:
            outward = outward or bool(angle.max() >= .5)
        elif outward and angle.min() <= .5:
            count += 1
            outward = False
    return count
