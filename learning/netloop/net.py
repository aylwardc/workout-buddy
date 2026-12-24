import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

FS = 25.0
C = 16
DIL = (1, 2, 4, 8, 16, 32, 64)


class Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.inp = nn.Conv1d(2, C, 7, padding=3)
        self.blocks = nn.ModuleList([nn.Conv1d(C, C, 5, padding=2 * d, dilation=d) for d in DIL])
        self.head = nn.Conv1d(C, 1, 1)

    def forward(self, x):                  # x: batch x 2 x time
        h = F.relu(self.inp(x))
        for b in self.blocks:
            h = h + F.relu(b(h))
        return F.softplus(self.head(h)).squeeze(1) / FS      # density per reading


def build():
    return Net()


class Two(nn.Module):
    def __init__(self):
        super().__init__()
        self.inp = nn.Conv1d(2, C, 7, padding=3)
        self.blocks = nn.ModuleList([nn.Conv1d(C, C, 5, padding=2 * d, dilation=d) for d in DIL])
        self.head = nn.Conv1d(C, 1, 1)          # the count: rep density
        self.phase = nn.Conv1d(C, 3, 1)         # neither, lifting, lowering

    def forward(self, x):
        h = F.relu(self.inp(x))
        for b in self.blocks:
            h = h + F.relu(b(h))
        return F.softplus(self.head(h)).squeeze(1) / FS, self.phase(h)


def features(s, a):
    return np.stack([np.asarray(s, 'float32') / 0.5, np.asarray(a, 'float32') / 3.0])
