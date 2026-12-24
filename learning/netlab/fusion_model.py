import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from netloop import net

# Velocity, acceleration, vertical velocity, lateral acceleration, three
# angular rates, relative swing angle, swing velocity.
POWERS = np.array([1, 2, 1, 2, 1, 1, 1, 0, 1, 1, 2], dtype='float32')


def inputs(arr):
    original = arr['x']
    x = np.vstack((original, np.zeros_like(original[:2])))
    # Route the first two filters to a clear hinge
    # motion. This is a sensor-only prior, not an exercise lookup. The
    # separate channels retain the original measurements for learning.
    if arr['swing'] and arr['angle'] >= 45:
        x[9:] = original[:2]
        x[0] = x[8]
        x[1] = np.clip(np.gradient(x[8]) * float(arr['fs']) / 6, -3, 3)
    return x


class Fusion(nn.Module):
    """Condition channel weights on this set's motion, ignoring batch padding."""
    def __init__(self, seed, richer):
        super().__init__()
        torch.manual_seed(seed)
        self.base = net.Two()
        self.richer = richer
        if richer:
            self.gate = nn.Sequential(nn.Linear(11, 12), nn.ReLU(), nn.Linear(12, 11), nn.Sigmoid())
            self.extra = nn.Conv1d(9, net.C, 7, padding=3, bias=False)
            nn.init.zeros_(self.extra.weight)
            nn.init.zeros_(self.gate[-2].weight)
            nn.init.zeros_(self.gate[-2].bias)

    def forward(self, x, mask):
        if not self.richer:
            return self.base(x[:, :2])
        rms = ((x.square() * mask[:, None]).sum(2) / mask.sum(1, keepdim=True)).sqrt()
        z = x * (2 * self.gate(rms))[:, :, None]
        h = F.relu(self.base.inp(z[:, :2]) + self.extra(z[:, 2:]))
        for layer in self.base.blocks:
            h = h + F.relu(layer(h))
        return F.softplus(self.base.head(h)).squeeze(1) / net.FS, self.base.phase(h)
