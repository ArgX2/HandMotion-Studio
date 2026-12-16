"""Manual finger curl correction: bend or open each finger on its own.

Every finger (thumb, index, middle, ring, pinky) has its own number: degrees of extra curl.
The joints of one finger move together (a finger closes all its joints at once): each joint
takes a share of the finger's number (the fingertip joint a bit less) and turns about its own
hinge, fixed in the parent bone: the axis square to both the finger and the palm's palmar
direction, so a positive number closes the finger toward the palm and a negative one opens it.
A finger whose number is 0 is left exactly as tracked.

Tracked joints keep their own bends unless that finger is linked; corrections move a
finger's joints together.

No joint bends backwards: FLOOR is the lowest flexion of a joint measured from a straight
finger (not from the rig's rest pose, which is often curled), for tracked motion and
corrections alike, and none folds past CEILING.

The sideways lock (off unless asked for) also removes what a finger cannot do: the joints above
the knuckle only bend and straighten, a knuckle may spread by SPREAD but not over its neighbour,
none twists, and LOCKED_CEILING replaces CEILING. Ranges named by the user (crossed fingers) stay
as tracked sideways. The thumb's base is left alone.
"""

from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, Field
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
# lowest flexion from a straight finger (negative: backwards). A real knuckle gives a little;
# the two joints above it do not. The thumb's base is a saddle joint and keeps its rest limit.
FLOOR = {"finger": {1: -20.0, 2: 0.0, 3: 0.0}, "thumb": {2: 0.0, 3: 0.0}}
CEILING = 130.0  # no joint folds further than this from straight
# With the sideways lock on: flexion ceilings per finger joint (the thumb keeps CEILING) and how
# far a knuckle may spread to either side of its rest direction.
LOCKED_CEILING = {1: 90.0, 2: 110.0, 3: 90.0}
SPREAD = 20.0


def ceiling(role, lock):
    return LOCKED_CEILING[int(role[-1])] if lock and not role.startswith("thumb") else CEILING
NAMES = {"thumb": "엄지", "index": "검지", "middle": "중지", "ring": "약지", "pinky": "소지"}
THUMB_SHARE = 0.6  # the thumb closes less than the fingers for the same slider


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def flexion(before, after, axis):
    """Signed degrees from the bone before a joint to the bone after it, about the hinge."""
    a = before - axis * (before @ axis)
    b = after - axis * (after @ axis)
    return float(np.degrees(np.arctan2(np.cross(a, b) @ axis, a @ b)))


class FingerFix:
    def __init__(self, r, m, side, degrees, lock=False):
        """r: Rig, m: role -> node, side: "Right" | "Left", degrees: finger -> curl to add."""
        self.degrees = {f: float(degrees.get(f, 0.0)) for f in FINGERS}
        self.joints = {}
        self.knuckles = {}  # finger -> (position, rest direction, hinge axis) in the world
        self.floors = {}  # role -> (lowest flexion, bone before, bone after, hinge axis)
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
                kind = "thumb" if finger == "thumb" else "finger"
                limits = LIMITS[kind][k]
                hinge_axis = parent_world.T @ axis
                floor = FLOOR[kind].get(k)
                if floor is not None and node in r.parents:
                    came = pos - r.world[r.parents[node]][:3, 3]
                    goes = r.world[child][:3, 3] - pos if child is not None else came
                    before = parent_world.T @ came
                    after = rigmod.orientation(r.world[node]).T @ goes  # in the joint's own frame
                    if np.linalg.norm(before) > 1e-9 and np.linalg.norm(after) > 1e-9:
                        self.floors[role] = (floor, before, after, hinge_axis)
                        at_rest = flexion(before, rest.apply(after), hinge_axis)
                        limits = (min(floor - at_rest, 0.0), ceiling(role, True) - at_rest if lock and finger != "thumb" else limits[1])
                        if k == 1:
                            self.knuckles[finger] = (pos, direction, axis)
                self.joints[role] = (rest, hinge_axis, share, limits, finger)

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


def build(r, m, side, degrees, lock=False):
    """FingerFix, or None when there is nothing to add. degrees: finger -> curl."""
    if not any(degrees.get(f) for f in FINGERS):
        return None
    fix = FingerFix(r, m, side, degrees, lock)
    return fix if fix.joints else None


# Flexion of each joint, from a straight finger, at 100 percent closed (mode "keys").
CLOSED = {"finger": {1: 80.0, 2: 100.0, 3: 70.0}, "thumb": {2: 50.0, 3: 70.0}}
RANGE_BLEND = 0.08  # seconds a "curl" or "copy" range fades in and out


class FingerRange(BaseModel):
    """A correction of one finger for source frames start..end (inclusive).

    bridge: ignore the tracked bend there and turn straight from the pose before to the pose after.
    curl:   add `curl` degrees, like the finger sliders.
    copy:   hold the pose the finger had at source frame `ref`.
    keys:   replace the finger's bend with `keys`, [source frame, percent] key poses (0 straight,
            100 closed, see CLOSED), turning evenly from one to the next. From the AI redesign.
    """

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    finger: Literal["thumb", "index", "middle", "ring", "pinky"]
    mode: Literal["bridge", "curl", "copy", "keys"] = "bridge"
    curl: float = Field(default=0, ge=-90, le=90, allow_inf_nan=False)
    ref: int | None = Field(default=None, ge=0)
    keys: list[tuple[int, Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]]] | None = Field(default=None, max_length=32)


class FreeRange(BaseModel):
    """Source frames start..end where these fingers may move sideways and twist (crossed fingers)."""

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    fingers: list[Literal["thumb", "index", "middle", "ring", "pinky"]] = Field(min_length=1, max_length=5)


def freedom(ranges, samples, frame_times, offset):
    """finger -> 0..1 per sample: how far the sideways lock is lifted there (faded at the edges)."""
    times = np.array([offset + f["time"] for f in samples])
    out = {f: np.zeros(len(samples)) for f in FINGERS}
    for item in ranges:
        first, last = sorted((item.start, item.end))
        t0 = frame_times[min(first, len(frame_times) - 1)]
        t1 = frame_times[last + 1] - 1e-9 if last + 1 < len(frame_times) else float("inf")
        w = np.clip(1 - np.maximum(np.maximum(t0 - times, times - t1), 0) / RANGE_BLEND, 0, 1)
        for finger in item.fingers:
            out[finger] = np.maximum(out[finger], w)
    return out


def lock_sideways(r, m, side, samples, free=None):
    """Rebuild every finger joint of the result samples from a bend about its hinge and, for the
    knuckles, a limited spread. free: what freedom() returns, or None."""
    fix = FingerFix(r, m, side, {f: 1.0 for f in FINGERS})
    n = len(samples)
    free = free or {f: np.zeros(n) for f in FINGERS}
    flat, spread = {}, {}
    for role, (_, before, after, axis) in fix.floors.items():
        rest = fix.joints[role][0]
        bone = unit(after)
        at_rest = flexion(before, rest.apply(bone), axis)
        limit = SPREAD if role[-1] == "1" and not role.startswith("thumb") else 0.0
        flat[role], spread[role] = [None] * n, np.zeros(n)
        for i, f in enumerate(samples):
            if role not in (f.get("rotations") or {}):
                continue
            goes = R.from_quat(f["rotations"][role]).apply(bone)
            flat[role][i] = R.from_rotvec(axis * np.radians(flexion(before, goes, axis) - at_rest)) * rest
            side_angle = np.degrees(np.arcsin(np.clip(goes @ axis, -1, 1)))
            spread[role][i] = min(max(side_angle, -limit), limit)

    # neighbours may close up to parallel but never cross
    pairs = []
    for a, b in zip(FINGERS[1:], FINGERS[2:]):
        if a not in fix.knuckles or b not in fix.knuckles:
            continue
        (pos_a, dir_a, axis_a), (pos_b, dir_b, _) = fix.knuckles[a], fix.knuckles[b]
        toward = 1.0 if axis_a @ (pos_b - pos_a) >= 0 else -1.0
        apart = toward * np.degrees(np.arcsin(dir_b @ axis_a) - np.arcsin(dir_a @ axis_a))
        pairs.append((a, b, toward, max(float(apart), 0.0)))
    for i in range(n):
        for _ in range(3):
            for a, b, toward, allowed in pairs:
                one, two = f"{a}1", f"{b}1"
                if one not in spread or two not in spread or free[a][i] > 0 or free[b][i] > 0:
                    continue
                over = toward * (spread[one][i] - spread[two][i]) - allowed
                if over > 0:
                    spread[one][i] -= toward * over / 2
                    spread[two][i] += toward * over / 2

    for role, (_, _, after, axis) in fix.floors.items():
        bone, finger = unit(after), finger_of(role)
        for i, f in enumerate(samples):
            base = flat[role][i]
            if base is None:
                continue
            turn = unit(np.cross(base.apply(bone), axis))
            out = R.from_rotvec(turn * np.radians(spread[role][i])) * base
            if free[finger][i] > 0:
                tracked = R.from_quat(f["rotations"][role])
                out = R.from_rotvec((tracked * out.inv()).as_rotvec() * free[finger][i]) * out
            f["rotations"][role] = out.as_quat().tolist()
            f["axes"][role] = out.as_matrix().T.tolist()


def apply_ranges(r, m, side, ranges, samples, frame_times, offset):
    """Rewrite result samples in place. frame_times: source frame -> seconds; offset: the
    source time of the first sample."""
    usable = [i for i, f in enumerate(samples) if f.get("rotations")]
    if not usable:
        return
    times = np.array([offset + f["time"] for f in samples])
    tracked = [dict(f.get("rotations") or {}) for f in samples]

    def at(frame):
        return frame_times[min(frame, len(frame_times) - 1)]

    def put(i, role, rot):
        samples[i]["rotations"][role] = rot.as_quat().tolist()
        samples[i]["axes"][role] = rot.as_matrix().T.tolist()

    def mix(a, b, w):
        return R.from_rotvec((b * a.inv()).as_rotvec() * w) * a

    for item in ranges:
        first, last = sorted((item.start, item.end))
        t0 = at(first)
        t1 = frame_times[last + 1] - 1e-9 if last + 1 < len(frame_times) else float("inf")
        inside = [i for i in usable if t0 - 1e-9 <= times[i] <= t1]
        if not inside:
            continue
        roles = [f"{item.finger}{k}" for k in (1, 2, 3)]
        roles = [role for role in roles if role in tracked[inside[0]]]
        if item.mode == "bridge":
            before = max((i for i in usable if i < inside[0]), default=None)
            after = min((i for i in usable if i > inside[-1]), default=None)
            if before is None and after is None:
                continue
            a, b = (before if before is not None else after), (after if after is not None else before)
            span = times[b] - times[a]
            for i in inside:
                w = (times[i] - times[a]) / span if span > 0 else 0.0
                for role in roles:
                    put(i, role, mix(R.from_quat(tracked[a][role]), R.from_quat(tracked[b][role]), w))
            continue
        if item.mode == "keys":
            if not item.keys:
                continue
            keys = sorted(item.keys)
            percent = np.interp(times, [at(k) for k, _ in keys], [v for _, v in keys])
            fix = FingerFix(r, m, side, {f: 1.0 for f in FINGERS})
            closed = CLOSED["thumb" if item.finger == "thumb" else "finger"]
            for i in usable:
                w = min(max(1 - max(t0 - times[i], times[i] - t1, 0) / RANGE_BLEND, 0), 1)
                if not w:
                    continue
                for role in roles:
                    if role not in fix.floors:
                        continue
                    _, before, after, axis = fix.floors[role]
                    now = R.from_quat(samples[i]["rotations"][role])
                    turn = percent[i] / 100 * closed[int(role[-1])] - flexion(before, now.apply(after), axis)
                    turn = (turn + 180) % 360 - 180
                    put(i, role, R.from_rotvec(axis * np.radians(turn * w * w * (3 - 2 * w))) * now)
            continue
        curl = build(r, m, side, {item.finger: item.curl}) if item.mode == "curl" else None
        source = None
        if item.mode == "copy" and item.ref is not None:
            source = min(usable, key=lambda i: abs(times[i] - at(item.ref)))
        if curl is None and source is None:
            continue
        for i in usable:
            w = min(max(1 - max(t0 - times[i], times[i] - t1, 0) / RANGE_BLEND, 0), 1)
            if not w:
                continue
            for role in roles:
                now = R.from_quat(samples[i]["rotations"][role])
                wanted = curl.apply(role, now)[0] if curl else R.from_quat(tracked[source][role])
                put(i, role, mix(now, wanted, w * w * (3 - 2 * w)))


def keep_forward(r, m, side, samples, linked=(), lock=False):
    """No finger joint of any result sample bends backwards (or folds through the hand).

    A joint bent past 180 degrees reads as a large backward angle, so the angles are first
    followed through time: -178 right after 170 is 182, a fist closed too far.
    """
    fix = FingerFix(r, m, side, {f: 1.0 for f in FINGERS})
    for role, (floor, before, after, axis) in fix.floors.items():
        used = [f for f in samples if role in (f.get("rotations") or {})]
        if not used:
            continue
        rots = R.from_quat([f["rotations"][role] for f in used])
        angles = np.unwrap([flexion(before, turned, axis) for turned in rots.apply(after)], period=360)
        angles -= 360 * np.round(np.median(angles) / 360)
        for f, rot, angle in zip(used, rots, angles):
            turn = min(max(angle, floor), ceiling(role, lock)) - angle
            if abs(turn) < 1e-6:
                continue
            out = R.from_rotvec(axis * np.radians(turn)) * rot
            f["rotations"][role] = out.as_quat().tolist()
            f["axes"][role] = out.as_matrix().T.tolist()
    for finger in linked:
        link(fix, finger, samples, lock)


def link(fix, finger, samples, lock=False):
    """Make one finger's joints bend together: the same total, split by each joint's share."""
    roles = [f"{finger}{k}" for k in (1, 2, 3) if f"{finger}{k}" in fix.floors]
    share = {role: SHARE[int(role[-1])] for role in roles}
    for f in samples:
        if not roles or not all(role in (f.get("rotations") or {}) for role in roles):
            continue
        rots = {role: R.from_quat(f["rotations"][role]) for role in roles}
        bent = {role: flexion(fix.floors[role][1], rots[role].apply(fix.floors[role][2]), fix.floors[role][3]) for role in roles}
        total = sum(bent.values())
        for role in roles:
            floor, _, _, axis = fix.floors[role]
            want = min(max(total * share[role] / sum(share.values()), floor), ceiling(role, lock))
            out = R.from_rotvec(axis * np.radians(want - bent[role])) * rots[role]
            f["rotations"][role] = out.as_quat().tolist()
            f["axes"][role] = out.as_matrix().T.tolist()


def hinges(r, m, side, lock=False):
    """Hinge of every finger joint, for clients that preview a curl before the server answers.

    {role: {"finger", "axis" (in the parent bone's frame: premultiply the local rotation by a turn
    about it), "share" (part of the finger's value this joint takes), "limits" ([low, high] degrees
    of flexion from the rig's rest pose)}}. Independent of the curl values.
    """
    fix = FingerFix(r, m, side, {f: 1.0 for f in FINGERS}, lock)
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
