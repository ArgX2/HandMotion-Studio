"""The life between and inside key poses, taken from the filmed hand itself.

Keys and curves only say where a joint goes. A real hand never does just that: it keeps drifting while it
holds a pose, the joints of one finger do not run in step, a finger stirs when its neighbour moves, and
paths are bent. All of this is in the tracking and was dropped with the frames between the keys. Here it
comes back as a small turn on top of the keys: the filmed joint seen from what the *filmed* poses at the
same keys, joined by the filmed timing, would give. So a pose or timing edited on purpose stays edited,
and only the difference a straight line cannot make is added. Shaking is filtered out, size is limited.
"""

import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter
from scipy.spatial.transform import Rotation as R

from src.refine import keyposes

CALM = {"wrist": 0.022, "arm": 0.035}  # seconds of smoothing: about 7 and 4.5 Hz stay
FINGER_CALM = 0.035
HELD = 0.09  # seconds of smoothing while a pose is held: only slow drift is human there, the rest is shaking
MOST = {"wrist": 5.0, "arm": 3.0}  # degrees
FINGER_MOST = 12.0


def plain(track, ease=0.0):
    """The track with the filmed pose at each of its keys and the filmed timing: what an unedited
    reduction to these keys looks like. Keys held together share one pose, as in the track."""
    n = len(track.values[0])
    poses, k = [None] * len(track.keys), 0
    while k < len(track.keys):
        last = k
        while last < len(track.curves) and track.curves[last] is None:
            last += 1
        first, end = track.keys[k], track.keys[last]
        pose = keyposes.average(track.values, max(first - 1, 0), min(end + 1, n - 1))
        for j in range(k, last + 1):
            poses[j] = pose
        k = last + 1
    curves = [None if c is None else keyposes.filmed(track, a, b, ease) for c, a, b in zip(track.curves, track.keys, track.keys[1:])]
    return keyposes.Track(track.name, track.nodes, track.values, track.tolerance, track.keys, poses, curves, track.parts)


def leftover(track, fps):
    """Per channel (N, 3): degrees about the bone's own axes that the keys leave out, or None."""
    out = []
    held = np.zeros(len(track.values[0]))
    for a, b, curve in zip(track.keys, track.keys[1:], track.curves):
        if curve is None:
            held[a : b + 1] = 1
    held = gaussian_filter1d(held, 0.05 * fps, mode="nearest")[:, None]
    for part, filmed, line in zip(track.parts, track.values, keyposes.play(plain(track), len(track.values[0]))):
        if filmed.shape[1] != 4:
            out.append(None)
            continue
        off = (R.from_quat(line).inv() * R.from_quat(filmed)).as_rotvec(degrees=True)
        off = median_filter(off, size=(5, 1), mode="nearest")  # single jumps of the tracking
        quick, slow = (gaussian_filter1d(off, seconds * fps, axis=0, mode="nearest") for seconds in (CALM.get(part, FINGER_CALM), HELD))
        off = quick * (1 - held) + slow * held
        most = MOST.get(part, FINGER_MOST)
        size = np.linalg.norm(off, axis=1, keepdims=True)
        out.append(off * most * np.tanh(size / most) / np.maximum(size, 1e-9))
    return out


def add(values, extra, amount):
    """Channel values with `amount` of the leftover turns."""
    out = []
    for q, off in zip(values, extra):
        if off is None or amount <= 0:
            out.append(q)
            continue
        new = (R.from_quat(q) * R.from_rotvec(off * amount, degrees=True)).as_quat()
        out.append(np.where((new * q).sum(1, keepdims=True) < 0, -new, new))
    return out


TRAIL = 1 / 60  # seconds the last joint of a finger comes after the others
TRAIL_MOST = 5.0  # degrees it may hang back
STRIKE = 0.11  # seconds: keys closer than this are a strike or a contact, which must stay exact


def trail(q, keys, fps, amount):
    """A fingertip joint (N, 4) that arrives a moment after the rest of its finger."""
    n = len(q)
    exact = np.zeros(n)
    for a, b in zip(keys, keys[1:]):
        if (b - a) / fps < STRIKE:
            exact[max(a - 2, 0) : b + 3] = 1
    share = 1 - gaussian_filter1d(exact, 1.0, mode="nearest")
    share[exact > 0] = 0
    at = np.clip(np.arange(n) - TRAIL * fps * amount, 0, n - 1)
    i = np.minimum(at.astype(int), n - 2)
    late = q[i] + (q[i + 1] - q[i]) * (at - i)[:, None]
    off = (R.from_quat(q).inv() * R.from_quat(late)).as_rotvec(degrees=True)
    size = np.linalg.norm(off, axis=1, keepdims=True)
    off = off * TRAIL_MOST * np.tanh(size / TRAIL_MOST) / np.maximum(size, 1e-9) * share[:, None]
    new = (R.from_quat(q) * R.from_rotvec(off, degrees=True)).as_quat()
    return np.where((new * q).sum(1, keepdims=True) < 0, -new, new)
