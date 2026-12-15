"""Manual finger curl correction: bend or open every finger joint together.

Fingers move as a group (a fist closes all the joints at once), so the correction is one
number: degrees of extra curl. Each joint takes a share of it (the fingertip joint a bit
less) and turns about its own hinge, fixed in the parent bone: the axis square to both
the finger and the palm's palmar direction, so a positive number closes the hand toward the
palm and a negative one opens it.

Joints keep to what a finger can do. Where the tracked bend is already past a limit it is
never pulled back; the correction only stops at the limit.
"""

import numpy as np
from scipy.spatial.transform import Rotation as R

import rig as rigmod

FINGERS = ("thumb", "index", "middle", "ring", "pinky")
# Share of the curl each joint takes (knuckle, middle, fingertip joint).
SHARE = {1: 1.0, 2: 1.0, 3: 0.7}
# degrees of flexion from the rig's rest pose: (lowest, highest) per joint.
LIMITS = {
    "finger": {1: (-30.0, 90.0), 2: (-5.0, 110.0), 3: (-10.0, 80.0)},
    "thumb": {1: (-30.0, 60.0), 2: (-10.0, 70.0), 3: (-15.0, 80.0)},
}
THUMB_SHARE = 0.6  # the thumb closes less than the fingers for the same slider


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


class FingerFix:
    def __init__(self, r, m, side, degrees):
        """r: Rig, m: role -> node, side: "Right" | "Left", degrees: curl to add."""
        self.degrees = float(degrees)
        self.joints = {}
        if "wrist" not in m:
            return
        w = r.world[m["wrist"]][:3, 3]
        palmar = None
        if all(k in m for k in ("index1", "pinky1", "middle1")):
            try:
                z = rigmod.basis(
                    r.world[m["pinky1"]][:3, 3] - r.world[m["index1"]][:3, 3],
                    r.world[m["middle1"]][:3, 3] - w,
                )[:, 2]
                # z is the dorsal side of a right hand and the palmar side of a left hand
                palmar = -z if side == "Right" else z
            except ValueError:
                palmar = None
        if palmar is None:
            return
        for finger in FINGERS:
            for k in (1, 2, 3):
                role = f"{finger}{k}"
                if role not in m:
                    continue
                node = m[role]
                pos = r.world[node][:3, 3]
                child = m.get(f"{finger}{k + 1}")
                kids = r.nodes[node].get("children", [])
                if child is None and len(kids) == 1:
                    child = kids[0]
                if child is not None:
                    direction = r.world[child][:3, 3] - pos
                elif f"{finger}{k - 1}" in m:
                    direction = pos - r.world[m[f"{finger}{k - 1}"]][:3, 3]
                else:
                    direction = pos - w
                direction = unit(direction)
                target = palmar
                if finger == "thumb":
                    # the thumb closes across the palm, toward the other knuckles
                    across = r.world[m["middle1"]][:3, 3] - pos if "middle1" in m else 0 * palmar
                    across = across - direction * (across @ direction)
                    target = unit(palmar + 0.7 * unit(across)) if np.linalg.norm(across) > 1e-9 else palmar
                target = target - direction * (target @ direction)
                if np.linalg.norm(target) < 1e-6:
                    continue
                axis = unit(np.cross(direction, unit(target)))
                rest = R.from_matrix(rigmod.orientation(r.local[node]))
                parent_world = rigmod.orientation(r.world[node]) @ rest.as_matrix().T
                share = SHARE[k] * (THUMB_SHARE if finger == "thumb" else 1.0)
                limits = LIMITS["thumb" if finger == "thumb" else "finger"][k]
                self.joints[role] = (rest, parent_world.T @ axis, share, limits)

    def apply(self, role, rot):
        """Local rotation of one joint with the curl added. Returns (rotation, held)."""
        joint = self.joints.get(role)
        if joint is None or self.degrees == 0:
            return rot, False
        rest, axis, share, (lo, hi) = joint
        now = float(np.degrees((rot * rest.inv()).as_rotvec() @ axis))
        want = now + self.degrees * share
        lo, hi = min(lo, now), max(hi, now)
        held = want > hi + 1e-9 or want < lo - 1e-9
        extra = min(max(want, lo), hi) - now
        if abs(extra) < 1e-12:
            return rot, held
        return R.from_rotvec(axis * np.radians(extra)) * rot, held


def build(r, m, side, degrees):
    """FingerFix, or None when there is nothing to add."""
    if not degrees:
        return None
    fix = FingerFix(r, m, side, degrees)
    return fix if fix.joints else None


def describe(held):
    if not held:
        return None
    return f"손가락 관절 가동 범위 때문에 {held}개 관절 회전의 구부림 보정이 제한되었습니다"
