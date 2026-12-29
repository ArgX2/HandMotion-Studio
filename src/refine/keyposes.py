"""Reduce a tracked motion to its essential poses and join them with Bezier timing.

Counting 0 -> 5 -> 3 is tracked as 0 1 2 3 4 5 4 3. The poses on the way from 0 to 5 lie on the straight
line between the two, so they say nothing new; 5 and 3 do, because the motion turns or rests there.
The keys are the smallest set of poses whose connecting lines, each travelled with one Bezier timing
curve, explain the whole tracked motion (dynamic programming: every key must pay for itself). A key is
cheap where the hand rests or turns and dear while it is rushing through, because fingers that start
a little apart leave the straight line without making a new pose.

Fingers and arm get their own keys. Rotations are handled as quaternion components, exactly what the
curves of an animation program interpolate, so the .blend can hold the real keys and handles.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, median_filter
from scipy.optimize import least_squares

DEGREES = 2 * 180 / np.pi  # quaternion chord -> degrees, for small turns
WORTH = 0.1  # seconds a finger has to be `tolerance` off before a key is worth it
SLOW = 90.0  # degrees/s (rms over the joints) that is no rush at all
RUSH = 12.0  # how much dearer a key is at full speed
MOVES = 12.0  # degrees (rms) a finger must turn for its own timing to mean something
LONGEST = 3.0  # seconds between two keys while searching
SOFT = (0.42, 0.0, 0.58, 1.0)


@dataclass
class Options:
    tolerance: float = 12.0  # degrees per joint: larger keeps fewer keys
    arm_tolerance: float = 5.0
    rest: float = 8.0  # a stretch that changes less than this (rms over the joints) is a hold
    wrist_tolerance: float = 4.0
    wrist_rest: float = 3.0
    arm_rest: float = 4.0
    ease: float = 0.2  # 0: timing exactly as filmed, 1: the same soft ease everywhere


    @classmethod
    def detail(cls, tolerance, **other):
        """Everything scaled from the one number a person chooses, the finger tolerance."""
        share = tolerance / cls.tolerance
        return cls(tolerance=tolerance, arm_tolerance=cls.arm_tolerance * share, wrist_tolerance=cls.wrist_tolerance * share, **other)


@dataclass
class Track:
    """One group of channels that is keyed together."""

    name: str
    nodes: list
    values: list  # per channel (N, 3 or 4)
    tolerance: float
    keys: list = field(default_factory=list)  # sample indices
    poses: list = field(default_factory=list)  # per key: list of channel values
    curves: list = field(default_factory=list)  # per gap: None for a hold, (x1, y1, x2, y2), or {part: such a curve}
    parts: list = field(default_factory=list)  # per channel: the finger it belongs to


def bezier(curve, x):
    """Progress of a cubic timing curve (0,0) (x1,y1) (x2,y2) (1,1) at time fractions x."""
    x1, y1, x2, y2 = curve
    x = np.asarray(x, float)
    low, high = np.zeros_like(x), np.ones_like(x)
    for _ in range(30):  # x(s) only rises for 0 <= x1, x2 <= 1
        s = (low + high) / 2
        under = 3 * (1 - s) ** 2 * s * x1 + 3 * (1 - s) * s * s * x2 + s**3 < x
        low, high = np.where(under, s, low), np.where(under, high, s)
    s = (low + high) / 2
    return 3 * (1 - s) ** 2 * s * y1 + 3 * (1 - s) * s * s * y2 + s**3


GRID = np.linspace(0, 1, 65)
SHAPES = [(a, p, b, q) for a in (0.05, 0.33, 0.6, 0.9) for b in (0.1, 0.4, 0.67, 0.95) for p in (0.0, a) for q in (1.0, b)]
TABLE = np.array([bezier(c, GRID) for c in SHAPES])


def aligned(q):
    """Quaternions on one hemisphere through time."""
    q = np.array(q, float)
    flip = np.cumprod(np.where((q[1:] * q[:-1]).sum(1) < 0, -1, 1))
    q[1:] *= flip[:, None]
    return q


def features(track):
    """(N, D) in degrees: the rotations of the group, freed of single-frame spikes."""
    x = np.hstack([v * DEGREES for v in track.values if v.shape[1] == 4])
    return gaussian_filter1d(median_filter(x, size=(3, 1), mode="nearest"), 1.0, axis=0, mode="nearest")


def segment_cost(x, a, b):
    """Squared degrees left unexplained when the frames a..b become one Bezier-timed line."""
    if b - a < 2:
        return 0.0
    line = x[b] - x[a]
    length = line @ line
    inside = x[a + 1 : b] - x[a]
    total = (inside * inside).sum()
    if length < 1e-6:
        return total
    along = inside @ line  # progress * length
    at = np.arange(1, b - a) / (b - a) * (len(GRID) - 1)
    i = at.astype(int)
    w = at - i
    timing = TABLE[:, i] * (1 - w) + TABLE[:, np.minimum(i + 1, len(GRID) - 1)] * w
    # |inside - u line|^2 = |inside|^2 - 2 u (inside.line) + u^2 |line|^2
    return total + float((-2 * timing @ along + length * (timing * timing).sum(1)).min())


def haste(x, fps):
    """0..1 per sample: 0 resting or turning around, 1 at full speed between two poses."""
    speed = np.linalg.norm(np.gradient(x, axis=0), axis=1) * fps / np.sqrt(x.shape[1] / 4)  # rms degrees/s per joint
    speed = gaussian_filter1d(speed, 0.012 * fps, mode="nearest")
    size = 2 * int(0.2 * fps) + 1
    top = np.maximum(maximum_filter1d(speed, size, mode="nearest"), SLOW)
    return speed / top


def find_keys(x, fps, tolerance):
    """Sample indices of the essential poses."""
    n = len(x)
    if n < 3:
        return list(range(n))
    price = 3 * tolerance**2 * WORTH * fps * (1 + RUSH * haste(x, fps) ** 2)
    price[-1] = price[0]
    step = 2 if n > 60 else 1
    stops = sorted({*range(0, n, step), n - 1})
    reach = int(LONGEST * fps)
    best, back = np.full(len(stops), np.inf), np.zeros(len(stops), int)
    best[0] = 0
    for j in range(1, len(stops)):
        for i in range(j - 1, -1, -1):
            if stops[j] - stops[i] > reach:
                break
            if best[i] + price[stops[j]] >= best[j]:
                continue
            cost = best[i] + price[stops[j]] + segment_cost(x, stops[i], stops[j])
            if cost < best[j]:
                best[j], back[j] = cost, i
    keys, j = [], len(stops) - 1
    while True:
        keys.append(stops[j])
        if j == 0:
            break
        j = back[j]
    keys.reverse()
    for _ in range(3):  # move each key to its best frame
        moved = False
        for k in range(1, len(keys) - 1):
            around = [f for f in range(keys[k] - 3, keys[k] + 4) if keys[k - 1] < f < keys[k + 1]]
            cost = [segment_cost(x, keys[k - 1], f) + segment_cost(x, f, keys[k + 1]) + price[f] for f in around]
            new = around[int(np.argmin(cost))]
            moved, keys[k] = moved or new != keys[k], new
        if not moved:
            break
    return keys


def joint_change(track, a, b):
    """Turn of the joints between two key poses, rms degrees; one joint moving far counts as well."""
    turns = [2 * np.degrees(np.arccos(np.clip(abs(p @ q), 0, 1))) for p, q in zip(a, b) if len(p) == 4]
    return max(float(np.sqrt(np.mean(np.square(turns)))), max(turns) / 3) if turns else 0.0


def average(values, first, last):
    """Middle pose of some frames, spikes ignored."""
    out = []
    for v in values:
        m = np.median(v[first : last + 1], axis=0)
        out.append(m / np.linalg.norm(m) if len(m) == 4 else m)
    return out


def merged(keys, wanted, gap):
    """keys with the `wanted` ones added; an ordinary key closer than `gap` to a wanted one gives way."""
    first, last = keys[0], keys[-1]
    wanted = {w for w in wanted if first < w < last}
    return sorted({first, last} | wanted | {k for k in keys if all(abs(k - w) >= gap for w in wanted)})


def solve(track, fps, options, keys=None, wanted=()):
    """Fill keys, poses and timing curves of a track. `wanted` samples become keys in any case."""
    rest = {"wrist": options.wrist_rest, "arm": options.arm_rest}.get(track.name, options.rest)
    ease = 0.0 if track.name == "wrist" else options.ease  # a snap is its timing
    x = features(track)
    keys = find_keys(x, fps, track.tolerance) if keys is None else sorted({0, *keys, len(x) - 1})
    keys = merged(keys, wanted, 3)
    n = len(x)
    poses = [average(track.values, max(k - 1, 0), min(k + 1, n - 1)) for k in keys]
    holds = [joint_change(track, a, b) < rest for a, b in zip(poses, poses[1:])]
    i = 0
    while i < len(holds):  # neighbouring holds that stay in one pose become a single one
        j = i
        while j < len(holds) and holds[j] and joint_change(track, poses[i], poses[j + 1]) < rest:
            j += 1
        if j > i:
            pose = average(track.values, keys[i], keys[j])
            keys[i + 1 : j], holds[i:j] = [], [True]
            poses[i : j + 1] = [pose, pose]
        elif holds[i]:
            holds[i] = False
        i += 1
    curves = []
    for k, hold in enumerate(holds):
        curves.append(None if hold else filmed(track, keys[k], keys[k + 1], ease))
    track.keys, track.poses, track.curves = keys, poses, curves
    return track


def filmed(track, a, b, ease):
    """The timing the tracking shows between two samples, for every finger on its own: fingers do not
    leave and arrive together. One that hardly moves follows the others."""
    n = len(track.values[0])
    start = [np.asarray(v) for v in average(track.values, max(a - 1, 0), min(a + 1, n - 1))]
    end = [np.asarray(v) for v in average(track.values, max(b - 1, 0), min(b + 1, n - 1))]
    whole = timing(track, a, b, start, end, ease)
    names = list(dict.fromkeys(track.parts))
    if len(names) < 2:
        return whole
    out = {}
    for name in names:
        own = [i for i, p in enumerate(track.parts) if p == name]
        some = Track(name, [track.nodes[i] for i in own], [track.values[i] for i in own], track.tolerance)
        p, q = [start[i] for i in own], [end[i] for i in own]
        out[name] = timing(some, a, b, p, q, ease) if joint_change(some, p, q) > MOVES else whole
    return out


def curve_of(curve, part):
    return curve.get(part, SOFT) if isinstance(curve, dict) else curve


def timing(track, a, b, start, end, ease):
    """The Bezier curve nearest to how fast the filmed motion went from one key to the next."""
    if b - a < 2:
        return (1 / 3, 1 / 3, 2 / 3, 2 / 3)
    pairs = [(v[a : b + 1] * DEGREES, p * DEGREES, q * DEGREES) for v, p, q in zip(track.values, start, end) if len(p) == 4]
    line = np.concatenate([q - p for _, p, q in pairs])
    length = max(line @ line, 1e-9)
    went = np.clip(np.hstack([v - p for v, p, _ in pairs]) @ line / length, 0, 1)
    went = np.maximum.accumulate(went)  # going back a little is tracking noise
    at = np.linspace(0, 1, b - a + 1)
    guess = SHAPES[int(np.argmin([((bezier(c, at) - went) ** 2).sum() for c in SHAPES]))]
    found = least_squares(
        lambda c: np.concatenate((bezier(c, at) - went, 0.05 * (np.asarray(c) - SOFT))),
        np.clip(guess, 0.02, 0.98), bounds=([0, 0, 0, 0], [1, 1, 1, 1]), diff_step=1e-3, max_nfev=40,
    ).x
    return tuple(float(v) for v in (1 - ease) * found + ease * np.array(SOFT))


def play(track, count):
    """Channel values of every sample, from the keys and curves alone."""
    out = [np.zeros((count, v.shape[1])) for v in track.values]
    for k, curve in enumerate(track.curves):
        a, b = track.keys[k], track.keys[k + 1]
        at, ready = np.linspace(0, 1, b - a + 1), {}
        for c, (p, q) in enumerate(zip(track.poses[k], track.poses[k + 1])):
            part = track.parts[c] if track.parts else ""
            if part not in ready:
                ready[part] = np.zeros(b - a + 1) if curve is None else bezier(curve_of(curve, part), at)
            u = ready[part]
            v = p + (q - p) * u[:, None]
            out[c][a : b + 1] = v / np.linalg.norm(v, axis=1, keepdims=True) if len(p) == 4 else v
    return out
