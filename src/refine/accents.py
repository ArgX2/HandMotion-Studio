"""Snaps: the short, strong turns of a wrist or arm, found in the tracking and kept alive.

Reducing a motion to key poses rounds off exactly these: they last 3 to 8 frames. Here they are found by
their speed, their start and the end of their braking become keys of their own, and a small counter-move
is put before one that starts from rest. Running past the pose and settling is left to `springs`, so
that nothing overshoots twice.
"""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import median_filter
from scipy.spatial.transform import Rotation as R

FAST = 250.0  # degrees/s that count as a snap at the least
TURN = 12.0  # degrees it has to cover in one direction
QUIET = 0.35  # of the top speed: calm enough before the start to prepare for the move
BACK, MOST_BACK = 0.06, 2.0  # share of the turn, and degrees, of the counter-move
BEFORE, AFTER = 4, 3  # frames at 60 fps the counter-move takes up to the start, and to vanish


@dataclass
class Snap:
    start: int
    peak: int
    end: int
    axis: np.ndarray  # unit vector in the bone's own axes
    degrees: float
    speed: float  # degrees/s at the peak


def velocity(q, fps):
    """Degrees/s in the bone's own axes between neighbouring samples, single-frame spikes removed."""
    r = R.from_quat(q)
    step = (r[:-1].inv() * r[1:]).as_rotvec(degrees=True) * fps
    return median_filter(step, size=(3, 1), mode="nearest")


def find(q, fps):
    """The snaps of one rotation channel (N, 4)."""
    v = velocity(q, fps)
    speed = np.linalg.norm(v, axis=1)
    rest = float(np.median(speed))
    limit = max(FAST, rest + 5 * float(np.median(np.abs(speed - rest))))
    out, i, n = [], 0, len(speed)
    turns = R.from_quat(q)
    while i < n:
        if speed[i] <= limit:
            i += 1
            continue
        j = i
        while j + 1 < n and speed[j + 1] > limit and v[j + 1] @ v[i : j + 1].sum(0) > 0:  # a reversal starts another one
            j += 1
        peak = i + int(speed[i : j + 1].argmax())
        way = v[peak] / speed[peak]
        a, b = i, j + 1
        along = v @ way
        while a > 0 and 0.15 * speed[peak] < along[a - 1] <= along[a]:
            a -= 1
        while b < n and 0.15 * speed[peak] < along[b] <= along[b - 1]:
            b += 1
        turn = (turns[a].inv() * turns[b]).as_rotvec(degrees=True)
        size = float(np.linalg.norm(turn))
        if j > i and size >= TURN:  # two samples in a row: one alone is a tracking jump
            out.append(Snap(a, peak, b, turn / size, size, float(speed[peak])))
        i = j + 1
    return out


def prepare(q, snaps, fps, amount):
    """A counter-move of 1 to 2 degrees before every snap that starts from a calm hand."""
    if amount <= 0 or not snaps:
        return q
    speed = np.linalg.norm(velocity(q, fps), axis=1)
    before, after = (max(2, round(k * fps / 60)) for k in (BEFORE, AFTER))
    extra = np.zeros((len(q), 3))
    at = np.arange(len(q))
    for s in snaps:
        calm = speed[max(s.start - before, 0) : s.start]
        if len(calm) < before or calm.mean() > QUIET * s.speed:
            continue
        way = np.where(at <= s.start, (at - s.start + before) / before, (s.start + after - at) / after)
        way = np.clip(way, 0, 1)
        extra -= np.outer(way * way * (3 - 2 * way), s.axis * min(BACK * s.degrees, MOST_BACK) * amount)
    return (R.from_quat(q) * R.from_rotvec(extra, degrees=True)).as_quat()


def compare(filmed, played, snaps, fps):
    """How much of every snap is left: [{frame, degrees, speed_kept, late_frames}]."""
    a, b = (np.linalg.norm(velocity(q, fps), axis=1) for q in (filmed, played))
    out = []
    for s in snaps:
        lo, hi = s.start, min(s.end, len(b))
        out.append({"frame": s.peak, "degrees": round(s.degrees), "speed_kept": round(float(b[lo:hi].max() / a[s.peak]), 2), "late_frames": lo + int(b[lo:hi].argmax()) - s.peak})
    return out
