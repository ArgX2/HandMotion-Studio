"""Muscle and tendon tension between the joints.

Inertia (springs.py) treats every joint as a loose mass of its own. In a hand they are tied together:
  - a muscle braces before a quick move and squeezes into the pose it reaches, then lets go a little;
  - neighbouring fingers share tendons, so a finger drags the ones beside it and is held back by them;
  - the finger tendons run over the wrist: bending it back closes the fingers, bending it in opens them,
    a hand that closes cocks the wrist back and one that opens lets it sink;
  - a working muscle makes its joint stiffer and calmer, a resting one leaves it loose.
Everything here follows from how the joints move and fades once they rest, so key poses stay as they are.
Angles are degrees of flexion.
"""

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import lfilter
from scipy.spatial.transform import Rotation as R

REST = {"thumb": (0, 15, 20), "finger": (35, 45, 20)}  # a hand that does nothing, per joint
FAR = 45.0  # degrees from rest where a pose takes clear effort
BRACE, BRACE_SECONDS, BRACE_MOST = 0.05, 0.05, 2.5  # share of the coming move, how early, limit
SQUEEZE, SQUEEZE_SECONDS, SQUEEZE_MOST = 0.07, 0.16, 4.0
TIED = {("index", "middle"): 0.07, ("middle", "ring"): 0.13, ("ring", "pinky"): 0.15}  # shared tendons
TIED_SECONDS, TIED_MOST = 0.15, 5.0
TIED_JOINTS = (0.7, 1.0, 0.6)
WRIST_PULL = (0.20, 0.14, 0.07)  # finger degrees per degree of wrist, per joint
WRIST_SECONDS, WRIST_MOST = 0.35, 4.0
COCK, COCK_MOST = 0.035, 2.5  # wrist degrees per degree of mean finger closing
STIFFER, CALMER = 0.3, 0.26  # added to the spring at full effort: share of frequency, damping
STRIKE = 0.055  # seconds: keys this close are a blow
TOUCH, TOUCH_SECONDS = 3.0, 0.25  # mm between the pads, and how long before the blow they may press
EARLY, FADE = 0.05, 0.14  # seconds: a muscle fires before the joint moves and goes on after it


def limit(x, most):
    return most * np.tanh(x / most)


def recent(x, fps, seconds):
    """How far x came lately: follows a move, then fades to zero within some `seconds`."""
    step = np.diff(x, axis=0, prepend=x[:1])
    return lfilter([1.0], [1.0, -np.exp(-1 / (fps * seconds))], step, axis=0)


def coming(x, fps, seconds):
    """How far x is about to go."""
    return -recent(x[::-1], fps, seconds)[::-1]


def share(keys, gap, fps):
    """1, and exactly 0 while thumb and finger press together before a blow and during it. gap: mm
    between their pads at every sample."""
    at, far = np.arange(len(gap)), np.full(len(gap), 9.0)
    for a, b in zip(keys, keys[1:]):
        if (b - a) / fps < STRIKE:
            first = a
            while first > 0 and a - first < TOUCH_SECONDS * fps and gap[first - 1] < TOUCH:
                first -= 1
            far = np.minimum(far, np.maximum(np.maximum(first - at, at - b), 0))
    x = np.clip(far / 4, 0, 1)
    return x * x * (3 - 2 * x)


def rest(role):
    return REST["thumb" if role.startswith("thumb") else "finger"][int(role[-1]) - 1]


def effort(bends, fps):
    """finger -> 0..1 at every sample: how hard its muscles work."""
    out = {}
    for finger in {role[:-1] for role in bends}:
        mine = [r for r in bends if r[:-1] == finger]
        far = np.mean([np.abs(bends[r] - rest(r)) for r in mine], axis=0)
        speed = np.max([np.abs(np.gradient(bends[r])) * fps for r in mine], axis=0)
        early = round(EARLY * fps)
        burst = np.append(speed[early:], np.full(min(early, len(speed)), speed[-1]))[: len(speed)]
        keep = np.exp(-1 / (fps * FADE))
        for i in range(1, len(burst)):
            burst[i] = max(burst[i], burst[i - 1] * keep)
        tone = 1 - (1 - 0.5 * np.tanh(far / FAR)) * (1 - np.tanh(burst / 500))
        out[finger] = gaussian_filter1d(tone, 0.02 * fps, mode="nearest")
    return out


def pull(bends, wrist, fps, amount):
    """({role: degrees to add}, degrees to add to the wrist). wrist: its bend towards the palm."""
    out = {}
    lately = {role: recent(x, fps, TIED_SECONDS) for role, x in bends.items()}
    turned = recent(wrist, fps, WRIST_SECONDS)
    for role, x in bends.items():
        finger, joint = role[:-1], int(role[-1]) - 1
        away = np.tanh((x - rest(role)) / 20)  # +1 bent, -1 stretched: the way its muscles work now
        squeeze = recent(x, fps, SQUEEZE_SECONDS)
        squeeze = np.where(squeeze * away > 0, squeeze * np.abs(away), 0)  # falling back to rest is passive
        extra = limit(SQUEEZE * squeeze, SQUEEZE_MOST) - limit(BRACE * coming(x, fps, BRACE_SECONDS), BRACE_MOST)
        drag = sum(
            hold * (lately[f"{b if a == finger else a}{joint + 1}"] - lately[role])
            for (a, b), hold in TIED.items()
            if finger in (a, b) and f"{b if a == finger else a}{joint + 1}" in bends
        )
        extra = extra + limit(TIED_JOINTS[joint] * drag, TIED_MOST)
        if finger != "thumb":
            extra = extra - limit(WRIST_PULL[joint] * turned, WRIST_MOST)
        out[role] = amount * extra
    closing = np.mean([v for role, v in lately.items() if not role.startswith("thumb")], axis=0)
    return out, -amount * limit(COCK * closing, COCK_MOST)


def turn(q, axis, degrees):
    """The joint turned about its hinge (given in the parent bone)."""
    new = (R.from_rotvec(np.outer(np.radians(degrees), axis)) * R.from_quat(q)).as_quat()
    return np.where((new * q).sum(1, keepdims=True) < 0, -new, new)
