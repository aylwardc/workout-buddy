"""Export a Two or rich Fusion model for lift_net.h."""
import struct
import zlib

import numpy as np

DIL = (1, 2, 4, 8, 16, 32, 64)


def write(model, path):
    """Write one little-endian float32 model to a local pathlib.Path."""
    path.write_bytes(_model_bytes(model.state_dict()))


def _model_bytes(state):
    rich = 'base.inp.weight' in state
    sd = {k[5:]: v for k, v in state.items() if k.startswith('base.')} if rich else state
    parts = [sd['inp.weight'], sd['inp.bias']]
    for j in range(7):
        parts += [sd['blocks.%d.weight' % j], sd['blocks.%d.bias' % j]]
    parts += [sd['head.weight'], sd['head.bias']]
    parts += [sd['phase.weight'], sd['phase.bias']]
    shapes = [(16, 2, 7), (16,)] + [(16, 16, 5), (16,)] * len(DIL)
    shapes += [(1, 16, 1), (1,), (3, 16, 1), (3,)]
    if rich:
        parts += [state[k] for k in ('extra.weight', 'gate.0.weight', 'gate.0.bias',
                                    'gate.2.weight', 'gate.2.bias')]
        shapes += [(16, 9, 7), (12, 11), (12,), (11, 12), (11,)]
    if len(state) != len(parts) or [tuple(p.shape) for p in parts] != shapes:
        raise ValueError('Unexpected model layout')
    flat = np.concatenate([p.detach().cpu().float().numpy().ravel() for p in parts]).astype('<f4')
    if not np.isfinite(flat).all():
        raise ValueError('Non-finite parameter')
    # Version, kind, hidden channels, blocks, inputs, kernel sizes, phase outputs.
    head = b'LNT1' + struct.pack('<8H', 1, 3 if rich else 2, 16, 7, 11 if rich else 2, 7, 5, 3)
    head += struct.pack('<7H', *DIL) + struct.pack('<I', len(flat))
    body = head + flat.tobytes()
    return body + struct.pack('<I', zlib.crc32(body) & 0xFFFFFFFF)
