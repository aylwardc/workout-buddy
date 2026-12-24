import numpy as np


def duplicate(x):
    # Speed is normalized the same way in both slots. A distinct axis,
    # even a correlated one, is still useful. Never mask the swing signal.
    return np.array_equal(x[0], x[2])


def without_copy(example):
    original = example['rich']
    if not duplicate(original):
        return example
    x = original.copy()
    x[2] = 0
    return dict(example, rich=x)
