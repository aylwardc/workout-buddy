import numpy as np
import torch
from torch.nn import functional as F

from netloop import both, net, swing
from . import fusion_model


def augment(rng, extra, d):
    """Keep Both's exact sample, time, amplitude and first two noise draws."""
    x = d['rich']
    t = x.shape[1]
    factor = rng.uniform(.8, 1.25)
    xi = np.linspace(0, t-1, int(t*factor))
    amp = rng.uniform(.85, 1.15)
    a = np.stack([np.interp(xi, np.arange(t), c) for c in x])
    for i, power in enumerate(fusion_model.POWERS):
        a[i] = a[i] / factor**int(power) * amp
    a[:2] += rng.normal(0, .02, a[:2].shape)
    a[2:] += extra.normal(0, .02, a[2:].shape)
    idx = np.clip(np.round(xi).astype(int), 0, t-1)
    return a.astype('float32'), d['y'][idx], d['w'][idx]


def train(data, keys, seed, rich, steps=both.STEPS):
    if not rich:
        return both.train(data, keys, seed, steps)
    model = fusion_model.Fusion(seed, True)
    rng = np.random.default_rng(seed)
    extra = np.random.default_rng([seed, 1])
    opt = torch.optim.Adam(model.parameters(), lr=both.LR)
    for _ in range(steps):
        batch = [data[keys[int(rng.integers(len(keys)))]] for _ in range(8)]
        items = [augment(rng, extra, d) for d in batch]
        length = max(len(y) for _, y, _ in items)
        x = np.zeros((8, len(fusion_model.POWERS), length), 'float32')
        y = np.zeros((8, length), 'int64')
        w, mask = np.zeros((2, 8, length), 'float32')
        for i, (a, b, c) in enumerate(items):
            x[i, :, :len(b)], y[i, :len(b)], w[i, :len(b)] = a, b, c
            mask[i, :len(b)] = 1
        weight, valid = torch.from_numpy(w), torch.from_numpy(mask)
        density, phase = model(torch.from_numpy(x), valid)
        counts = torch.tensor([float(d['n']) for d in batch])
        count_loss = ((density*valid).sum(1)-counts).abs().mean()
        ce = F.cross_entropy(phase, torch.from_numpy(y), reduction='none')
        loss = count_loss + (ce*weight).sum()/weight.sum().clamp_min(1)
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        opt.step()
    return model.eval()


@torch.no_grad()
def predict(models, example, rich):
    x = torch.from_numpy(example['rich' if rich else 'x'])[None]
    mask = torch.ones(1, x.shape[2])
    out = [m(x, mask) if rich else m(x) for m in models]
    counts = [float(o[0].sum()) for o in out]
    if not np.isfinite(counts).all():
        raise ValueError('non-finite prediction')
    estimate = round(float(np.mean(counts)), 3)
    lifts = both.runs_of(both.probs(out), 1, example['fs'])
    return dict(count=round(estimate), estimate=estimate, votes=counts, lifts=lifts)


def load(path, seed, rich):
    model = fusion_model.Fusion(seed, True) if rich else net.Two()
    model.load_state_dict(torch.load(path, weights_only=True, map_location='cpu'))
    return model.eval()


def swing_labels(arr, count, end):
    """Only use reviewed, count-matched swings when linear timings are absent."""
    if not (end and arr['swing'] and arr['angle'] >= 45):
        return None
    t = np.arange(arr['x'].shape[1])/float(arr['fs'])
    ts = np.arange(0, len(t)/float(arr['fs']), 1/swing.FS)
    xy = np.stack([np.interp(ts, t, c) for c in arr['x'][7:]])
    y = swing.targets(xy, count, end)
    if y is not None:
        return y[np.minimum(np.rint(t*swing.FS).astype(int), len(y)-1)]


def folds(labels):
    """Only prior days can qualify a model. Also prepare the next workout's weights."""
    for group in sorted({s['group'] for s in labels.values()}):
        keys = sorted(r for r, s in labels.items() if s['group'] == group)
        days = sorted({labels[r]['day'] for r in keys})
        for day in days + [None]:
            past = [r for r in keys if day is None or labels[r]['day'] < day]
            test = [r for r in keys if labels[r]['day'] == day]
            if sum(labels[r]['timed'] for r in past) < 2:
                past = []
            yield group, day, past, test
