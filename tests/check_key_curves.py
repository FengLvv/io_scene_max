# SPDX-License-Identifier: GPL-3.0-or-later
"""Check Bezier and TCB key evaluation and its use for PRS tracks.

Curve checks run with plain Python:  python tests/check_key_curves.py
In Blender they also check rig.py:   blender --background --factory-startup --python-exit-code 1 --python tests/check_key_curves.py
"""

import importlib.util
from math import isclose, sqrt
from pathlib import Path
from struct import pack
import sys

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("key_curves", ROOT / "source" / "key_curves.py")
key_curves = importlib.util.module_from_spec(spec)
spec.loader.exec_module(key_curves)


def close(first, second, tolerance=1e-6):
    return all(isclose(a, b, abs_tol=tolerance) for a, b in zip(first, second))


def bezier_position(tick, value, in_tangent=(0, 0, 0), out_tangent=(0, 0, 0), flags=0, legacy=False):
    record = pack("<iI3f3f3f", tick, flags, *value, *in_tangent, *out_tangent)
    return record + bytes((56 if legacy else 80) - len(record))


def tcb_record(tick, value, tension=0.0, continuity=0.0, bias=0.0, ease_in=0.0, ease_out=0.0):
    size = len(value)
    record = pack(f"<iI{size}f5f", tick, 0, *value, tension, continuity, bias, ease_in, ease_out)
    return record + bytes({3: 64, 4: 92}[size] - len(record))


def hermite(p0, m0, p1, m1, t):
    return (p0 * (2 * t ** 3 - 3 * t ** 2 + 1) + m0 * (t ** 3 - 2 * t ** 2 + t)
            + p1 * (3 * t ** 2 - 2 * t ** 3) + m1 * (t ** 3 - t ** 2))


# Bezier position: tangents are value units per tick and become cubic controls.
payload = (bezier_position(0, (0, 0, 0), out_tangent=(0.01, 0, 0))
           + bezier_position(4800, (10, 0, 0), in_tangent=(0.01, 0, 0)))
curve = key_curves.parse_keys(0x2526, payload)
p1, p2 = 0.01 * 4800 / 3, 10 + 0.01 * 4800 / 3
t = 0.25
expected = 3 * p1 * (1 - t) ** 2 * t + 3 * p2 * (1 - t) * t ** 2 + 10 * t ** 3
assert curve.curved and close(curve.sample(1200), (expected, 0, 0))
assert close(curve.sample(-100), (0, 0, 0)) and close(curve.sample(9999), (10, 0, 0))

# 3ds Max 3 records carry the same fields in 56 bytes.
legacy = (bezier_position(0, (0, 0, 0), out_tangent=(0.01, 0, 0), legacy=True)
          + bezier_position(4800, (10, 0, 0), in_tangent=(0.01, 0, 0), legacy=True))
assert close(key_curves.parse_keys(0x2524, legacy).sample(1200), (expected, 0, 0))

# A step outgoing tangent holds the key value until the next key.
step = bezier_position(0, (1, 2, 3), flags=2 << 10) + bezier_position(4800, (5, 5, 5))
assert close(key_curves.parse_keys(0x2526, step).sample(4799), (1, 2, 3))

# Records that do not fill whole keys are rejected rather than shifted.
try:
    key_curves.parse_keys(0x2526, payload[:-4])
except ValueError:
    pass
else:
    raise AssertionError("truncated keys were accepted")

# TCB with zero tension, continuity and bias at even spacing is Catmull-Rom.
values = (0.0, 4.0, 2.0, 6.0)
payload = b"".join(tcb_record(4800 * i, (v, 0, 0)) for i, v in enumerate(values))
curve = key_curves.parse_keys(0x2521, payload)
m1, m2 = (values[2] - values[0]) / 2, (values[3] - values[1]) / 2
for t in (0.25, 0.5, 0.75):
    assert isclose(curve.sample(4800 * (1 + t))[0], hermite(values[1], m1, values[2], m2, t), abs_tol=1e-9)
assert all(isclose(curve.sample(4800 * i)[0], v, abs_tol=1e-9) for i, v in enumerate(values))

# Ease out of a key slows the start of the following segment.
eased = key_curves.parse_keys(0x2521, tcb_record(0, (0, 0, 0), ease_out=1.0) + tcb_record(4800, (10, 0, 0)))
plain = key_curves.parse_keys(0x2521, tcb_record(0, (0, 0, 0)) + tcb_record(4800, (10, 0, 0)))
assert eased.sample(960)[0] < plain.sample(960)[0]

# TCB rotation passes through its keys and stays normalized. Values are the
# caller's oriented (x, y, z, w) quaternions.
half = sqrt(0.5)
rotations = ((0, 0, 0, 1), (0, 0, half, half), (half, 0, 0, half))
curve = key_curves.parse_keys(0x2522, b"".join(tcb_record(2400 * i, q) for i, q in enumerate(rotations)),
                              rotation=True)
for index, quaternion in enumerate(rotations):
    sample = curve.sample(2400 * index)
    assert close(sample, quaternion) or close(sample, tuple(-c for c in quaternion))
assert all(isclose(sum(c * c for c in curve.sample(tick)), 1.0, abs_tol=1e-9) for tick in range(0, 4801, 300))

# Linear keys are written at the saved times; curves also at each frame between.
assert key_curves.sample_ticks({0, 4800}, 160, False) == [0, 4800]
ticks = key_curves.sample_ticks({80, 800}, 160, True)
assert ticks == [80, 160, 320, 480, 640, 800]

print("key curve checks passed")

try:
    import bpy  # noqa: F401
except ImportError:
    sys.exit(0)

from mathutils import Matrix, Vector

sys.path.insert(0, str(ROOT))
from source import rig  # noqa: E402


class Chunk:
    def __init__(self, types, data=None, children=(), refs=()):
        self.types = types
        self.data = data
        self.children = list(children)
        self.refs = list(refs)

    def get_first(self, tag):
        return next((item for item in self.children if item.types == tag), None)


def guid(node):
    return node.types if node else None


def refs(node):
    return node.refs if node else []


# A Max 3 Bezier Position controller keeps its keys in the 56-byte layout.
keys = Chunk(0x2524, legacy)
prs = Chunk(rig.PRS, refs=(Chunk(0x2008, children=(keys,)), None, None))
transform = rig._decode_prs(prs, guid, refs, lambda _: Matrix.Identity(4))
assert transform.curved and not transform.approximate
assert (transform.matrix(1200).translation - Vector((expected, 0, 0))).length < 1e-5

# TCB rotation is sampled through its keys instead of between them linearly.
rotation = Chunk(0x442313, children=(Chunk(0x2522, b"".join(tcb_record(2400 * i, q)
                                                          for i, q in enumerate(rotations))),))
prs = Chunk(rig.PRS, refs=(None, rotation, None))
transform = rig._decode_prs(prs, guid, refs, lambda _: Matrix.Identity(4))
assert transform.curved
turned = transform.matrix(2400) @ Vector((1, 0, 0))
assert (turned - Vector((0, -1, 0))).length < 1e-5 or (turned - Vector((0, 1, 0))).length < 1e-5

print("rig key curve checks passed")
