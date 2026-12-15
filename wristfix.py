"""Manual wrist correction added on top of the tracked wrist rotation.

The player turns the hand with a gizmo. The turn is stored as one rotation in rig world
axes (``delta``) and multiplied onto the tracked wrist orientation of every frame, so the
original motion keeps its own changes over time and only gains a constant correction.

The correction may not push the hand past what a wrist can do. The rotation relative to
the rest pose is split into the three real wrist motions, measured against the forearm:

  twist     turning about the forearm axis (pronation/supination)
  flexion   bending toward / away from the palm
  deviation bending toward the thumb / little finger side

and each is limited on its own. A limit only stops the *correction*: where the tracked
motion alone is already beyond a limit it is left as it is, never pulled back, and a
joint tracked past a limit may still be corrected SLACK degrees further.
"""

import numpy as np
from scipy.spatial.transform import Rotation as R

import rig as rigmod

# degrees: (lowest, highest). Flexion and deviation are what the wrist joint itself bends
# from the rig's rest pose (a hand straight in line with the forearm); deviation is kept
# symmetric (radial ~20, ulnar ~30). Twist is what the forearm turns the hand: ±85° around
# the neutral hand (thumb up), see WristFix.twist_window for where that sits in the rig.
LIMITS = {
    "twist": (-85.0, 85.0),
    "flexion": (-70.0, 70.0),
    "deviation": (-25.0, 25.0),
}
NAMES = ("twist", "flexion", "deviation")
# The tracked angles are estimates (the forearm roll is not even observed), so where a joint
# was tracked past its limit the player may still move it this far further, instead of the
# correction being dropped altogether.
SLACK = {"twist": 45.0, "flexion": 30.0, "deviation": 30.0}


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def parse(q):
    """[x, y, z, w] -> Rotation, or None when it is no turn at all."""
    if q is None:
        return None
    q = np.asarray(q, float)
    if not np.isfinite(q).all() or np.linalg.norm(q) < 1e-9:
        return None
    rot = R.from_quat(q)
    return None if rot.magnitude() < 1e-9 else rot


class WristFix:
    def __init__(self, r, m, delta, elbow=None):
        """r: Rig, m: role -> node, delta: Rotation (world axes), elbow: world position of
        the joint above the wrist (the forearm axis runs from it to the wrist)."""
        self.delta = delta
        wrist = m["wrist"]
        self.wrist_rest = R.from_matrix(rigmod.orientation(r.local[wrist]))
        world = rigmod.orientation(r.world[wrist])
        self.rest_parent = R.from_matrix(world @ self.wrist_rest.as_matrix().T)
        w = r.world[wrist][:3, 3]
        if elbow is None:
            elbow = self.find_elbow(r, wrist, w, world)
        forearm = unit(w - np.asarray(elbow, float))
        if np.linalg.norm(forearm) < 1e-9:
            forearm = world[:, 1]
        normal = None
        if all(k in m for k in ("index1", "pinky1", "middle1")):
            try:
                palm = rigmod.basis(
                    r.world[m["pinky1"]][:3, 3] - r.world[m["index1"]][:3, 3],
                    r.world[m["middle1"]][:3, 3] - w,
                )
                normal = palm[:, 2]
            except ValueError:
                normal = None
        if normal is None:
            normal = world[:, 2]
        normal = normal - forearm * (normal @ forearm)  # palm normal square to the forearm
        if np.linalg.norm(normal) < 1e-6:
            normal = np.cross(forearm, [1.0, 0.0, 0.0])
            if np.linalg.norm(normal) < 1e-6:
                normal = np.cross(forearm, [0.0, 0.0, 1.0])
        normal = unit(normal)
        across = unit(np.cross(forearm, normal))
        # columns: across the palm (flexion axis), forearm (twist axis), palm normal
        self.axes = world.T @ np.column_stack([across, forearm, normal])
        # Where the neutral hand (thumb up) sits, as a twist from the rig's rest pose. A rig
        # resting palm-down is ~90° pronated, so it can only turn one way from there.
        neutral = 0.0
        thumb = m.get("thumb1")
        if thumb is not None:
            a = r.world[thumb][:3, 3] - w
            a = a - forearm * (a @ forearm)
            b = np.array([0.0, 1.0, 0.0])
            b = b - forearm * (b @ forearm)
            if np.linalg.norm(a) > 1e-6 and np.linalg.norm(b) > 0.2:
                a, b = unit(a), unit(b)
                neutral = float(np.degrees(np.arctan2(np.cross(a, b) @ forearm, a @ b)))
        self.twist_window = (neutral + LIMITS["twist"][0], neutral + LIMITS["twist"][1])
        self.twist_centre = neutral

    @staticmethod
    def find_elbow(r, wrist, w, world):
        """The forearm bone (elbow joint) nearest to the wrist, whichever side it is on, so
        a hand in a detached branch still gets its real forearm axis."""
        best = None
        for side in ("Right", "Left"):
            rows = r.arm(side)
            fore = rows[-1]
            i = fore["id"] if fore["id"] is not None else fore.get("suggested")
            if i is None:
                continue
            d = float(np.linalg.norm(r.world[i][:3, 3] - w))
            if best is None or d < best[0]:
                best = (d, r.world[i][:3, 3])
        if best is not None:
            return best[1]
        above = r.chain(wrist)[:-1]
        return r.world[above[-1]][:3, 3] if above else w - world[:, 1]

    def angles(self, rot):
        """(twist, flexion, deviation) in degrees of a wrist rotation, from rest.

        Swing-twist split about the forearm axis: rotation = swing * twist. The swing turns
        about axes square to the forearm, its components being flexion (across the palm)
        and deviation (palm normal). Unlike Euler angles this stays correct past 90°."""
        rel = R.from_matrix(self.axes.T @ (self.wrist_rest.inv() * rot).as_matrix() @ self.axes)
        x, y, z, w = rel.as_quat()
        if w < 0:
            x, y, z, w = -x, -y, -z, -w
        twist = 2 * np.arctan2(y, w)
        swing = rel * R.from_rotvec([0, -twist, 0])
        s = swing.as_rotvec()
        return np.degrees([twist, s[0], s[2]])

    def rotation(self, angles):
        twist, flexion, deviation = np.radians(angles)
        rel = R.from_rotvec([flexion, 0, deviation]) * R.from_rotvec([0, twist, 0])
        return self.wrist_rest * R.from_matrix(self.axes @ rel.as_matrix() @ self.axes.T)

    def apply(self, rot, parent=None):
        """Wrist local rotation under ``parent`` (default: the rest parent) with the
        correction added. Returns (rotation, True when a limit held the correction back)."""
        p = self.rest_parent if parent is None else parent
        final = p.inv() * self.delta * p * rot
        base = self.angles(rot)
        want = self.angles(final)
        # Angles wrap: read the base twist next to the window and the corrected one next
        # to the base, so a turn past ±180° continues instead of jumping to the far side.
        c = self.twist_centre
        base[0] = c + (base[0] - c + 180.0) % 360.0 - 180.0
        want[0] = base[0] + (want[0] - base[0] + 180.0) % 360.0 - 180.0
        out = want.copy()
        held = False
        for i, name in enumerate(NAMES):
            lo, hi = self.twist_window if i == 0 else LIMITS[name]
            # Inside the range: the range itself. Tracked past an end: that end moves out
            # to the tracked angle plus the margin, so it is never pulled back.
            if base[i] > hi:
                hi = base[i] + SLACK[name]
            elif base[i] < lo:
                lo = base[i] - SLACK[name]
            if want[i] > hi + 1e-9 or want[i] < lo - 1e-9:
                out[i] = min(max(want[i], lo), hi)
                held = True
        if not held:
            return final, False
        return self.rotation(out), True


def build(r, m, offset, elbow=None):
    """WristFix for the clip's offset quaternion, or None when there is nothing to add."""
    delta = parse(offset)
    if delta is None or "wrist" not in m:
        return None
    return WristFix(r, m, delta, elbow)


def describe(held):
    if not held:
        return None
    t, f, d = (LIMITS[n][1] for n in NAMES)
    return (
        f"손목 가동 범위(전완 비틀기는 엄지가 위를 보는 자세 기준 ±{t:.0f}°, 굽힘 ±{f:.0f}°, 좌우 꺾임 ±{d:.0f}°) 때문에 "
        f"{held}개 프레임의 보정 회전이 제한되었습니다"
    )
