import numpy as np
import torch

from netloop import both


@torch.no_grad()
def phases(models, d, rich):
    x = torch.from_numpy(d['rich' if rich else 'x'])[None]
    mask = torch.ones(1, x.shape[2])
    outputs = [m(x, mask) if rich else m(x) for m in models]
    probabilities = both.probs(outputs)
    # Use the same margin interpolation, gap closing and duration rule as
    # the personal lifting intervals, including for the return phase.
    def intervals(c):
        return [[float(a), float(b)] for a, b in both.runs_of(probabilities, c, d['fs'])]
    return dict(lift=intervals(1), lower=intervals(2), neither=intervals(0),
                states=probabilities.argmax(axis=0).tolist(), fs=float(d['fs']))
