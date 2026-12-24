import numpy as np
import torch
import torch.nn.functional as F

from . import net as N

STEPS, LR = 500, 1e-3           # halves/__main__.py
SEEDS = (0, 1, 2)
torch.set_num_threads(2)


def has_marks(m):
    """A set the net may be taught on: marks with at least one lift and no reason the calculation could not read it."""
    return bool(m) and not m.get('why') and bool(m.get('lifts'))


def label(s, a, fs, m, n):
    """halves.data for one set: x the net's input; y per reading 0 neither, 1 lifting, 2 lowering; w the weight (all
    readings when the lowerings are there, all but one, else the lifting ones only)."""
    T = len(s); t = np.arange(T) / fs
    y = np.zeros(T, 'int64')
    if m is None:
        # The total is known, but none of the phase classes (including rest) is.
        return dict(x=N.features(s, a), y=y, w=np.zeros(T, 'float32'), fs=fs, n=n, full=False)
    for a_, b in m['lows']:
        y[(t >= a_) & (t <= b)] = 2
    for a_, b in m['lifts']:
        y[(t >= a_) & (t <= b)] = 1
    full = len(m['lows']) >= len(m['lifts']) - 1      # the lowerings are (all but one) there: "neither" is known
    w = np.ones(T, 'float32') if full else (y == 1).astype('float32')
    return dict(x=N.features(s, a), y=y, w=w, fs=fs, n=n, full=full)


def aug(rng, d):
    x, y, w = d['x'], d['y'], d['w']; T = x.shape[1]
    f = rng.uniform(0.8, 1.25); n = int(T * f); xi = np.linspace(0, T - 1, n); amp = rng.uniform(0.85, 1.15)
    o = np.stack([np.interp(xi, np.arange(T), c) for c in x]); o[0] = o[0] / f * amp; o[1] = o[1] / f ** 2 * amp
    o += rng.normal(0, 0.02, o.shape); idx = np.clip(np.round(xi).astype(int), 0, T - 1)
    return o.astype('float32'), y[idx], w[idx]


def train(D, tr, seed, steps=STEPS):
    """twojobs.train(tr, seed, last_only=False) with OFF = 0. D: recording -> label()'s dict; tr: sorted recordings."""
    torch.manual_seed(seed); rng = np.random.default_rng(seed)
    net = N.Two()
    for _n, p in net.named_parameters():
        p.requires_grad = True
    opt = torch.optim.Adam([p for p in net.parameters() if p.requires_grad], lr=LR); net.train()
    for _ in range(steps):
        ks = [tr[int(rng.integers(len(tr)))] for _ in range(8)]
        items = [aug(rng, D[k]) for k in ks]
        T = max(len(y) for _, y, _ in items)
        X = np.zeros((8, 2, T), 'float32'); Y = np.zeros((8, T), 'int64'); W = np.zeros((8, T), 'float32'); Mk = np.zeros((8, T), 'float32')
        for i, (x, y, w) in enumerate(items):
            X[i, :, :len(y)] = x; Y[i, :len(y)] = y; W[i, :len(y)] = w; Mk[i, :len(y)] = 1
        den, lo = net(torch.from_numpy(X))
        cnt = ((den * torch.from_numpy(Mk)).sum(1) - torch.tensor([float(D[k]['n']) for k in ks])).abs().mean()
        ce = F.cross_entropy(lo, torch.from_numpy(Y), reduction='none'); W = torch.from_numpy(W)
        loss = cnt + (ce * W).sum() / W.sum().clamp_min(1)
        opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_([p for p in net.parameters() if p.requires_grad], 1.0); opt.step()
    net.eval(); return net


def teach(D, tr, steps=STEPS):
    tr = sorted(tr)
    return [train(D, tr, s, steps) for s in SEEDS]


def probs(outs):
    return np.mean([F.softmax(o[1], 1)[0].numpy() for o in outs], 0)


def read(nets, s, a, fs):
    """(count, lifts): the mean over the nets of the density's sum, and the lifting stretches of the averaged classes."""
    counts, lifts = readings(nets, s, a, fs)
    return float(np.mean(counts)), lifts


def readings(nets, s, a, fs):
    """Keep each independent count for the replay agreement check."""
    x = N.features(s, a)
    with torch.no_grad():
        outs = [n(torch.from_numpy(x)[None]) for n in nets]
    return [o[0].sum().item() for o in outs], runs_of(probs(outs), 1, fs)


def runs_of(p, c, fs, min_s=0.25):
    """Stretches where class c is the most likely, the edges placed between readings where its margin over the other
    two crosses nothing. A gap of two readings or fewer is closed; a stretch under min_s is dropped."""
    mg = p[c] - np.max(np.delete(p, c, 0), 0)
    on = mg > 0
    i = 0; T = len(on); segs = []
    while i < T:
        if on[i]:
            j = i
            while j + 1 < T and (on[j + 1] or (j + 3 < T and on[j + 2]) or (j + 3 < T and on[j + 3])):
                j += 1
            while not on[j]:
                j -= 1
            a = i - mg[i] / (mg[i] - mg[i - 1]) if i > 0 and mg[i] != mg[i - 1] else float(i)
            b = j + mg[j] / (mg[j] - mg[j + 1]) if j + 1 < T and mg[j] != mg[j + 1] else float(j)
            if (b - a) / fs >= min_s:
                segs.append((a / fs, b / fs))
            i = j + 1
        else:
            i += 1
    return segs
