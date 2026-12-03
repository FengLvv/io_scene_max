# SPDX-FileCopyrightText: 2026 BlenderMax contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Evaluate saved Linear, Bezier and TCB keys of position, rotation and scale.

Ported from BlenderMax (https://github.com/Tzeentchnet/BlenderMax),
``source/max_animation.py``, where the same evaluation runs with NumPy and is
checked against its corpus. This version uses only the standard library so it
can be read and tested without Blender.

Every key starts with ``int32 time`` (4800 ticks per second) and ``uint32
flags``, followed by the value. Curve fields sit at fixed offsets per layout:

* Bezier position and scale store incoming and outgoing tangents for the
  first three components. Position tangents are value units per tick, scale
  tangents value units per second. Flag bits 10-12 equal to 2 mark a step
  (hold) outgoing tangent.
* TCB keys store tension, continuity, bias, ease-in and ease-out.

Weighted Bezier handle lengths and the relative angle-axis data of TCB
rotation keys are not used.
"""

from bisect import bisect_right
from math import acos, atan2, cos, isfinite, sin, sqrt
from struct import Struct


TICKS_PER_SECOND = 4800
EPSILON = 2.220446049250313e-16  # float64 machine epsilon


class Layout:
    __slots__ = ("components", "stride", "kind", "in_offset", "out_offset", "tcb_offset", "tangent_scale")

    def __init__(self, components, stride, kind, in_offset=None, out_offset=None,
                 tcb_offset=None, tangent_scale=1.0):
        self.components = components
        self.stride = stride
        self.kind = kind
        self.in_offset = in_offset
        self.out_offset = out_offset
        self.tcb_offset = tcb_offset
        self.tangent_scale = tangent_scale


LAYOUTS = {
    0x2513: Layout(3, 20, "LINEAR"),
    0x2514: Layout(4, 24, "LINEAR"),
    0x2515: Layout(7, 36, "LINEAR"),
    0x2521: Layout(3, 64, "TCB", tcb_offset=20),
    0x2522: Layout(4, 92, "TCB", tcb_offset=24),
    0x2523: Layout(7, 112, "TCB", tcb_offset=36),
    # 3ds Max 3 writes the shorter Bezier records under the same classes.
    0x2524: Layout(3, 56, "BEZIER", 20, 32),
    0x2526: Layout(3, 80, "BEZIER", 20, 32),
    0x2519: Layout(7, 92, "BEZIER", 36, 64, tangent_scale=1.0 / TICKS_PER_SECOND),
    0x2528: Layout(7, 148, "BEZIER", 36, 64, tangent_scale=1.0 / TICKS_PER_SECOND),
}

# Key chunks each controller class can hold, newest layout first.
CONTROLLER_KEY_CHUNKS = {
    0x2002: (0x2513,),          # Linear Position
    0x2008: (0x2526, 0x2524),   # Bezier Position
    0x442312: (0x2521,),        # TCB Position
    0x2003: (0x2514,),          # Linear Rotation
    0x442313: (0x2522,),        # TCB Rotation
    0x2004: (0x2515,),          # Linear Scale
    0x2010: (0x2528, 0x2519),   # Bezier Scale
    0x442315: (0x2523,),        # TCB Scale
}

_HEAD = Struct("<iI")
_TRIPLE = Struct("<3f")
_TCB = Struct("<5f")


def _finite(values):
    return all(isfinite(value) for value in values)


def parse_keys(chunk_id, payload, orient=None, rotation=False):
    """Decode one key chunk into a :class:`KeyCurve`.

    ``orient`` converts each saved value to the caller's convention; rotation
    values must come out as ``(x, y, z, w)`` of a Blender-space quaternion.
    Records are sorted by tick; of several keys at one tick the last is kept.
    """
    layout = LAYOUTS[chunk_id]
    if len(payload) % layout.stride:
        raise ValueError(f"key chunk 0x{chunk_id:x} has {len(payload)} bytes, "
                         f"not a multiple of {layout.stride}")
    value_format = Struct(f"<{layout.components}f")
    records = {}
    for offset in range(0, len(payload), layout.stride):
        tick, flags = _HEAD.unpack_from(payload, offset)
        value = value_format.unpack_from(payload, offset + 8)
        incoming = outgoing = tcb = None
        if layout.kind == "BEZIER":
            incoming = _TRIPLE.unpack_from(payload, offset + layout.in_offset)
            outgoing = _TRIPLE.unpack_from(payload, offset + layout.out_offset)
        elif layout.kind == "TCB":
            tcb = _TCB.unpack_from(payload, offset + layout.tcb_offset)
        fields = value + (incoming or ()) + (outgoing or ()) + (tcb or ())
        if not _finite(fields):
            raise ValueError(f"non-finite key in chunk 0x{chunk_id:x}")
        records[tick] = (orient(value) if orient else value, flags, incoming, outgoing, tcb)
    times = tuple(sorted(records))
    keys = [records[tick] for tick in times]
    return KeyCurve(
        layout.kind,
        times,
        tuple(key[0] for key in keys),
        rotation=rotation,
        flags=tuple(key[1] for key in keys),
        in_tangents=tuple(key[2] for key in keys) if layout.kind == "BEZIER" else None,
        out_tangents=tuple(key[3] for key in keys) if layout.kind == "BEZIER" else None,
        tcb=tuple(key[4] for key in keys) if layout.kind == "TCB" else None,
        tangent_scale=layout.tangent_scale,
    )


def _segment(times, tick):
    """Lower and upper key index, span and clamped factor of ``tick``."""
    upper = bisect_right(times, tick)
    lower = min(max(upper - 1, 0), len(times) - 1)
    upper = min(upper, len(times) - 1)
    span = times[upper] - times[lower]
    factor = (tick - times[lower]) / span if span else 0.0
    return lower, upper, span, min(max(factor, 0.0), 1.0)


def _lerp(start, end, factor):
    return tuple(a + (b - a) * factor for a, b in zip(start, end))


def _tcb_factors(tcb, times, index):
    tension, continuity, bias = tcb[index][:3]
    previous_time = next_time = 1.0
    if 0 < index < len(times) - 1:
        half_span = 0.5 * (times[index + 1] - times[index - 1])
        previous_time = (times[index] - times[index - 1]) / half_span
        next_time = (times[index + 1] - times[index]) / half_span
        previous_time += abs(continuity) * (1.0 - previous_time)
        next_time += abs(continuity) * (1.0 - next_time)
    half_tension = 0.5 * (1.0 - tension)
    return (
        half_tension * (1.0 - continuity) * (1.0 + bias) * previous_time,
        half_tension * (1.0 + continuity) * (1.0 - bias) * previous_time,
        half_tension * (1.0 + continuity) * (1.0 + bias) * next_time,
        half_tension * (1.0 - continuity) * (1.0 - bias) * next_time,
    )


def _tcb_ease(factor, ease_out, ease_in):
    total = ease_out + ease_in
    if total > 1.0:
        ease_out /= total
        ease_in /= total
    if not 0.0 < factor < 1.0 or ease_out + ease_in == 0.0:
        return factor
    scale = 1.0 / (2.0 - ease_out - ease_in)
    if ease_out != 0.0 and factor < ease_out:
        return scale / ease_out * factor * factor
    if factor < 1.0 - ease_in:
        return scale * (2.0 * factor - ease_out)
    if ease_in != 0.0:
        return 1.0 - scale / ease_in * (1.0 - factor) ** 2
    return factor


def _add(*vectors):
    return tuple(sum(parts) for parts in zip(*vectors))


def _scale(vector, factor):
    return tuple(value * factor for value in vector)


def _tcb_vector_tangents(times, values, tcb):
    count = len(times)
    zero = (0.0,) * len(values[0])
    incoming = [zero] * count
    outgoing = [zero] * count
    if count <= 1:
        return incoming, outgoing
    if count == 2:
        delta = _add(values[1], _scale(values[0], -1.0))
        outgoing[0] = _scale(delta, 1.0 - tcb[0][0])
        incoming[1] = _scale(delta, 1.0 - tcb[1][0])
        return incoming, outgoing
    for index in range(1, count - 1):
        in_previous, in_next, out_previous, out_next = _tcb_factors(tcb, times, index)
        previous_delta = _add(values[index], _scale(values[index - 1], -1.0))
        next_delta = _add(values[index + 1], _scale(values[index], -1.0))
        incoming[index] = _add(_scale(previous_delta, in_previous), _scale(next_delta, in_next))
        outgoing[index] = _add(_scale(previous_delta, out_previous), _scale(next_delta, out_next))
    first_delta = _add(values[1], _scale(values[0], -1.0))
    outgoing[0] = _scale(_add(_scale(first_delta, 3.0), _scale(incoming[1], -1.0)), 0.5 * (1.0 - tcb[0][0]))
    last_delta = _add(values[-1], _scale(values[-2], -1.0))
    incoming[-1] = _scale(_add(_scale(last_delta, 3.0), _scale(outgoing[-2], -1.0)), 0.5 * (1.0 - tcb[-1][0]))
    return incoming, outgoing


# Quaternions below are (w, x, y, z) tuples.

def _q_normalize(q):
    length = sqrt(sum(c * c for c in q))
    if length <= EPSILON:
        return (1.0, 0.0, 0.0, 0.0)
    return tuple(c / length for c in q)


def _q_multiply(left, right):
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return (
        lw * rw - lx * rx - ly * ry - lz * rz,
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
    )


def _q_log_difference(start, end):
    difference = _q_normalize(_q_multiply((start[0], -start[1], -start[2], -start[3]), end))
    vector = difference[1:]
    length = sqrt(sum(c * c for c in vector))
    if length <= EPSILON:
        return (0.0, 0.0, 0.0)
    return _scale(vector, atan2(length, difference[0]) / length)


def _q_exp(vector):
    angle = sqrt(sum(c * c for c in vector))
    if angle <= EPSILON:
        return (1.0, 0.0, 0.0, 0.0)
    return (cos(angle), *_scale(vector, sin(angle) / angle))


def _q_slerp(start, end, factor):
    start = _q_normalize(start)
    end = _q_normalize(end)
    cosine = sum(a * b for a, b in zip(start, end))
    if cosine < 0.0:
        end = _scale(end, -1.0)
        cosine = -cosine
    cosine = min(max(cosine, -1.0), 1.0)
    if cosine > 1.0 - 1e-8:
        return _q_normalize(_add(start, _scale(_add(end, _scale(start, -1.0)), factor)))
    angle = acos(cosine)
    sine = sin(angle)
    return _q_normalize(_add(_scale(start, sin((1.0 - factor) * angle) / sine),
                             _scale(end, sin(factor * angle) / sine)))


def _q_squad(start, start_control, end_control, end, factor):
    return _q_slerp(_q_slerp(start, end, factor), _q_slerp(start_control, end_control, factor),
                    2.0 * factor * (1.0 - factor))


def _tcb_quaternion_controls(times, quaternions, tcb):
    quaternions = [_q_normalize(q) for q in quaternions]
    for index in range(1, len(quaternions)):
        if sum(a * b for a, b in zip(quaternions[index - 1], quaternions[index])) < 0.0:
            quaternions[index] = _scale(quaternions[index], -1.0)
    incoming = list(quaternions)
    outgoing = list(quaternions)
    if len(quaternions) <= 1:
        return quaternions, incoming, outgoing
    for index, quaternion in enumerate(quaternions):
        previous_log = _q_log_difference(quaternions[index - 1], quaternion) if index > 0 else None
        next_log = _q_log_difference(quaternion, quaternions[index + 1]) if index + 1 < len(quaternions) else None
        previous_log = previous_log or next_log
        next_log = next_log or previous_log
        in_previous, in_next, out_previous, out_next = _tcb_factors(tcb, times, index)
        incoming_delta = _scale(_add(_scale(previous_log, 1.0 - in_previous), _scale(next_log, -in_next)), 0.5)
        outgoing_delta = _scale(_add(_scale(previous_log, out_previous), _scale(next_log, out_next - 1.0)), 0.5)
        incoming[index] = _q_normalize(_q_multiply(quaternion, _q_exp(incoming_delta)))
        outgoing[index] = _q_normalize(_q_multiply(quaternion, _q_exp(outgoing_delta)))
    return quaternions, incoming, outgoing


class KeyCurve:
    """Saved keys of one position, rotation or scale controller."""

    def __init__(self, kind, times, values, *, rotation=False, flags=None, in_tangents=None,
                 out_tangents=None, tcb=None, tangent_scale=1.0):
        self.kind = kind
        self.times = tuple(times)
        self.values = tuple(tuple(value) for value in values)
        self.rotation = rotation
        self.flags = flags
        self.in_tangents = in_tangents
        self.out_tangents = out_tangents
        self.tcb = tcb
        self.tangent_scale = tangent_scale
        self._controls = None

    @property
    def curved(self):
        """True when segments between keys are not straight interpolation."""
        return self.kind != "LINEAR" and len(self.times) > 1

    def sample(self, tick):
        if not self.times:
            raise ValueError("curve has no keys")
        if self.rotation:
            w, x, y, z = self._sample_rotation(tick)
            return (x, y, z, w)
        lower, upper, span, factor = _segment(self.times, tick)
        if self.kind == "BEZIER":
            return self._sample_bezier(lower, upper, span, factor)
        if self.kind == "TCB":
            return self._sample_tcb(lower, upper, factor)
        return _lerp(self.values[lower], self.values[upper], factor)

    def _sample_bezier(self, lower, upper, span, factor):
        start, end = self.values[lower], self.values[upper]
        if self.flags is not None and (self.flags[lower] >> 10) & 0x7 == 2:
            return start
        result = list(_lerp(start, end, factor))
        reach = span * self.tangent_scale / 3.0
        inverse = 1.0 - factor
        for axis in range(len(self.in_tangents[0])):
            first = start[axis]
            last = end[axis]
            first_control = first + self.out_tangents[lower][axis] * reach
            last_control = last + self.in_tangents[upper][axis] * reach
            result[axis] = (first * inverse ** 3 + 3.0 * first_control * inverse ** 2 * factor
                            + 3.0 * last_control * inverse * factor ** 2 + last * factor ** 3)
        return tuple(result)

    def _sample_tcb(self, lower, upper, factor):
        eased = _tcb_ease(factor, self.tcb[lower][4], self.tcb[upper][3])
        start, end = self.values[lower], self.values[upper]
        result = list(_lerp(start, end, eased))
        if self._controls is None:
            count = min(3, len(self.values[0]))
            self._controls = _tcb_vector_tangents(self.times, [v[:count] for v in self.values], self.tcb)
        incoming, outgoing = self._controls
        squared = eased * eased
        cubed = squared * eased
        blend = 3.0 * squared - 2.0 * cubed
        for axis in range(len(outgoing[0])):
            result[axis] = (start[axis] * (1.0 - blend) + end[axis] * blend
                            + outgoing[lower][axis] * (cubed - 2.0 * squared + eased)
                            + incoming[upper][axis] * (cubed - squared))
        return tuple(result)

    def _sample_rotation(self, tick):
        lower, upper, _span, factor = _segment(self.times, tick)
        quaternions = [(w, x, y, z) for x, y, z, w in self.values]
        if self.kind == "TCB":
            if self._controls is None:
                self._controls = _tcb_quaternion_controls(self.times, quaternions, self.tcb)
            aligned, incoming, outgoing = self._controls
            eased = _tcb_ease(factor, self.tcb[lower][4], self.tcb[upper][3])
            return _q_squad(aligned[lower], outgoing[lower], incoming[upper], aligned[upper], eased)
        return _q_slerp(quaternions[lower], quaternions[upper], factor)


def sample_ticks(times, ticks_per_frame, curved):
    """Ticks to key: the saved key times, plus every frame between the first
    and last key when a segment is curved so linear Blender keys follow it."""
    times = sorted(times)
    if not curved or len(times) < 2 or ticks_per_frame <= 0:
        return times
    first = -(-times[0] // ticks_per_frame)
    last = times[-1] // ticks_per_frame
    frames = (frame * ticks_per_frame for frame in range(int(first), int(last) + 1))
    return sorted(set(times).union(frames))
