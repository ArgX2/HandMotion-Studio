"""Manual finger curl correction: bend or open each finger on its own.

Every finger (thumb, index, middle, ring, pinky) has its own number: degrees of extra curl.
The joints of one finger move together (a finger closes all its joints at once): each joint
takes a share of the finger's number (the fingertip joint a bit less) and turns about its own
hinge, fixed in the parent bone: the axis square to both the finger and the palm's palmar
direction, so a positive number closes the finger toward the palm and a negative one opens it.
A finger whose number is 0 is left exactly as tracked.

Joints keep to what a finger can do. Where the tracked bend is already past a limit it is
never pulled back; the correction only stops at the limit.
"""

import numpy as np
from scipy.spatial.transform import Rotation as R

from src.core import rig as rigmod

FINGERS = ("thumb", "index", "middle", "ring", "pinky")
# Share of the curl each joint takes (knuckle, middle, fingertip joint).
SHARE = {1: 1.0, 2: 1.0, 3: 0.7}
# degrees of flexion from the rig's rest pose: (lowest, highest) per joint.
LIMITS = {
    "finger": {1: (-30.0, 90.0), 2: (-5.0, 110.0), 3: (-10.0, 80.0)},
    "thumb": {1: (-30.0, 60.0), 2: (-10.0, 70.0), 3: (-15.0, 80.0)},
}
NAMES = {"thumb": "엄지", "index": "검지", "middle": "중지", "ring": "약지", "pinky": "소지"}
THUMB_SHARE = 0.6  # the thumb closes less than the fingers for the same slider


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


class FingerFix:
    def __init__(self, r, m, side, degrees):
        """r: Rig, m: role -> node, side: "Right" | "Left", degrees: finger -> curl to add."""
        self.degrees = {f: float(degrees.get(f, 0.0)) for f in FINGERS}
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
            if not self.degrees[finger]:
                continue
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
                self.joints[role] = (rest, parent_world.T @ axis, share, limits, finger)

    def apply(self, role, rot):
        """Local rotation of one joint with the curl added. Returns (rotation, held)."""
        out, held, _ = self.apply_detail(role, rot)
        return out, held

    def apply_detail(self, role, rot):
        """Like apply, plus the degrees really added to this joint (after the limits): (rotation, held, extra)."""
        joint = self.joints.get(role)
        if joint is None:
            return rot, False, 0.0
        rest, axis, share, (lo, hi), finger = joint
        now = float(np.degrees((rot * rest.inv()).as_rotvec() @ axis))
        want = now + self.degrees[finger] * share
        lo, hi = min(lo, now), max(hi, now)
        held = want > hi + 1e-9 or want < lo - 1e-9
        extra = min(max(want, lo), hi) - now
        if abs(extra) < 1e-12:
            return rot, held, 0.0
        return R.from_rotvec(axis * np.radians(extra)) * rot, held, extra


def per_finger(curl=0.0, curls=None):
    """Finger -> degrees: the all-finger `curl` plus each finger's own number."""
    return {f: float(curl) + float((curls or {}).get(f, 0.0)) for f in FINGERS}


def finger_of(role):
    return role.rstrip("123")


def build(r, m, side, degrees):
    """FingerFix, or None when there is nothing to add. degrees: finger -> curl."""
    if not any(degrees.get(f) for f in FINGERS):
        return None
    fix = FingerFix(r, m, side, degrees)
    return fix if fix.joints else None


def hinges(r, m, side):
    """Hinge of every finger joint, for clients that preview a curl before the server answers.

    {role: {"finger", "axis" (in the parent bone's frame: premultiply the local rotation by a turn
    about it), "share" (part of the finger's value this joint takes), "limits" ([low, high] degrees
    of flexion from the rig's rest pose)}}. Independent of the curl values.
    """
    fix = FingerFix(r, m, side, {f: 1.0 for f in FINGERS})
    return {
        role: {
            "finger": finger,
            "axis": [float(v) for v in axis],
            "share": float(share),
            "limits": [float(limits[0]), float(limits[1])],
        }
        for role, (_, axis, share, limits, finger) in fix.joints.items()
    }


def describe(held):
    """held: finger -> number of joint rotations whose correction hit a limit."""
    held = {f: n for f, n in held.items() if n}
    if not held:
        return None
    names = ", ".join(f"{NAMES[f]} {n}개" for f, n in held.items())
    return f"손가락 관절 가동 범위 때문에 구부림 보정이 제한되었습니다: {names} 관절 회전"
