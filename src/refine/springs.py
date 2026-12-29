"""Inertia and elasticity on top of key poses.

A finger is a small mass on a springy tendon. The key poses say where the muscles pull it; the mass
answers late when it starts, runs past the pose when it is stopped and swings back. With e the
distance between the two:   e'' + 2 z w e' + w^2 e = acceleration of the target.
So the effect needs no hand-placed keys: a hard stop overshoots visibly, a gentle one hardly at all,
and at rest the pose is exact again. Fingers have their own frequency, so they never move as one
block. A swing of the whole hand pushes on the fingers in the same way.
"""

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial.transform import Rotation as R

FREQUENCY = {"thumb": 7.6, "index": 7.2, "middle": 6.6, "ring": 6.0, "pinky": 6.4, "arm": 5.0, "wrist": 8.0}  # Hz
DAMPING = {"arm": 0.6, "wrist": 0.62}
FINGER_DAMPING = 0.42
MOST = {"arm": 1.6}  # degrees a joint may leave its key pose
FINGER_MOST = 9.0
DRAG = 0.3  # share of the hand's angular acceleration the knuckles feel
WRIST_MOST = np.array([4.0, 2.0, 2.0])  # degrees: bending, sideways, about the forearm
SUBSTEPS = 8
DEGREES = 360 / np.pi  # quaternion chord -> degrees


def lag(push, fps, hertz, damping):
    """The spring's answer e(t) to an acceleration (N, D), semi-implicit Euler. hertz and damping are
    numbers or one value per sample. Between samples the target runs straight, so it changes speed
    only at the samples: each push is a kick there. Spread over the frame it would come half a frame
    late, which showed as a stutter in strikes."""
    hertz, damping = (np.broadcast_to(np.asarray(k, float), len(push)) for k in (hertz, damping))
    dt = 1 / fps / SUBSTEPS
    e, v = np.zeros(push.shape[1]), np.zeros(push.shape[1])
    out = np.zeros_like(push)
    for i in range(len(push)):
        out[i] = e
        w, z = 2 * np.pi * hertz[i], damping[i]
        v = v + push[i] / fps
        for _ in range(SUBSTEPS):
            v = v - dt * (2 * z * w * v + w * w * e)
            e = e + dt * v
    return out


def acceleration(x, fps):
    """Second difference: a sudden stop keeps its full impulse however few frames it takes."""
    padded = np.vstack([x[:1], x, x[-1:]])
    return (padded[2:] - 2 * padded[1:-1] + padded[:-2]) * fps * fps


def soften(e, most):
    """Limit the size of e (N, D) smoothly to `most` degrees."""
    size = np.linalg.norm(e, axis=1, keepdims=True) * DEGREES
    return e * np.where(size > 1e-9, most * np.tanh(size / most) / np.maximum(size, 1e-9), 1.0)


def swing(turns, fps):
    """Angular acceleration (rad/s^2) of the hand in its own axes, from its world rotations."""
    step = (turns[:-1].inv() * turns[1:]).as_rotvec() * fps
    speed = gaussian_filter1d(np.vstack([step, step[-1:]]), 1.0, axis=0, mode="nearest")
    return np.gradient(speed, axis=0) * fps


def apply(values, parts, distal, fps, elastic, push=None, stiffer=None, calmer=None):
    """Channels with inertia. values: (N,4) or (N,3) arrays; parts: finger or "arm" per channel;
    distal: 1..3 per channel (0: arm). push: per channel (N,4) extra acceleration or None.
    stiffer, calmer: {part: per sample} share added to the frequency, and damping added."""
    if elastic <= 0:
        return [v.copy() for v in values]
    out = []
    for i, (v, part, joint) in enumerate(zip(values, parts, distal)):
        if v.shape[1] != 4:
            out.append(v.copy())
            continue
        force = acceleration(v, fps)
        if push is not None and push[i] is not None:
            force = force + push[i]
        hertz = FREQUENCY[part] * (1 - 0.06 * max(joint - 1, 0))  # the tip is the loosest
        hertz = hertz * (1 + (stiffer or {}).get(part, 0.0))
        e = lag(force, fps, hertz, DAMPING.get(part, FINGER_DAMPING) + (calmer or {}).get(part, 0.0))
        moved = v - soften(e * elastic, MOST.get(part, FINGER_MOST) * min(elastic, 1.5))
        out.append(moved / np.linalg.norm(moved, axis=1, keepdims=True))
    return out


def wrist(q, frame, fps, amount):
    """The wrist runs past its pose and settles within some 8 frames. frame: 3x3, rows are the bending,
    sideways and lengthwise axis in the bone; each has its own limit."""
    if amount <= 0:
        return q
    e = lag(acceleration(q, fps), fps, FREQUENCY["wrist"], DAMPING["wrist"])
    run = q - e
    run = R.from_quat(run / np.linalg.norm(run, axis=1, keepdims=True))
    base = R.from_quat(q)
    off = (base.inv() * run).as_rotvec(degrees=True) @ frame.T
    most = WRIST_MOST * amount
    off = most * np.tanh(off * amount / most)
    new = (base * R.from_rotvec(off @ frame, degrees=True)).as_quat()
    return np.where((new * q).sum(1, keepdims=True) < 0, -new, new)


def bends(rots, before, after, axis):
    """Flexion of one joint at every sample (degrees); see fingerfix.flexion."""
    a = before - axis * (before @ axis)
    b = rots.apply(after)
    b = b - np.outer(b @ axis, axis)
    return np.degrees(np.arctan2(np.cross(a, b) @ axis, b @ a))


GIVE = 3.0  # degrees the ligaments yield when a joint is thrown against its end


def within(q, before, after, axis, low, high):
    """Turn the samples that left the joint's range back: it is caught over GIVE degrees, not cut off."""
    rots = R.from_quat(q)
    angle = bends(rots, before, after, axis)
    past = angle - np.clip(angle, low, high)
    turn = GIVE * np.tanh(past / GIVE) - past
    if np.abs(turn).max() < 1e-6:
        return q
    new = (R.from_rotvec(np.outer(np.radians(turn), axis)) * rots).as_quat()
    return np.where((new * q).sum(1, keepdims=True) < 0, -new, new)
