"""Shoulder-to-hand arm motion driven by the estimated wrist position.

The video gives a wrist position only as image coordinates and a hand-size ratio, so
the result is an *estimate*: it is smoothed, anchored to the first tracked frame and
limited to what the rig's arm can reach.

Rig layout handled (see ``ArmPlan``): the arm chain clavicle > deltoid > upper arm >
forearm is solved with a two-bone IK plus a small shoulder share. The hand either hangs
below the forearm (``hand_under_arm``: it just follows) or lives in a separate branch
(Blender/Sketchfab exports put ``forearm.X.001 > hand.X`` beside the arm under
``_rootJoint``). For the separate branch its root gets a translation and a rotation
track so it stays glued to the wrist the IK reached.
"""

import contextvars
import math
import re
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from scipy.ndimage import gaussian_filter1d
from scipy.spatial.transform import Rotation as R

from src.core import rig as rigmod
from src.arm import wristfix
from src.core.errors import AppError, issue

GAP_LIMIT = 0.080000001  # same rule as motion.process
FOV = math.radians(60)  # assumed horizontal field of view of the camera
ELBOW_MAX = math.radians(172)  # interior angle at full extension
ELBOW_MIN = math.radians(25)  # interior angle fully bent
CLAVICLE_LIMIT = math.radians(18)
DELTOID_LIMIT = math.radians(25)
SWING_LIMIT = math.radians(150)
WRIST_LIMIT = math.radians(75)
POLE_ADJUST_LIMIT = math.radians(45)
CLAVICLE_ASSIST = 0.24
WRIST_TRAVEL = 0.045  # metres, maximum displacement from the reached IK tip
SHOULDER_ASSIST = math.radians(8)
ASSIST_SPEED = 0.18  # m/s, change of the requested wrist displacement
ROLE_OF_BRANCH = "handroot"


ELBOW_BLEND = 0.25  # seconds over which a range's elbow angle eases in and out


class ElbowRange(BaseModel):
    """Elbow angle for source frames start..end (inclusive); overrides ArmOptions.elbow_deg."""

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    deg: float = Field(ge=-90, le=90, allow_inf_nan=False)


def elbow_at(options, spans, t):
    """(angle, hold 0..1) at clip time t. hold says how much the player, rather than
    the solver, owns the elbow: 1 inside a range or whenever a whole-clip angle is set."""
    angle, hold = options.elbow_deg, 1.0 if options.elbow_deg else 0.0
    for t0, t1, deg in spans:
        w = min(max(1 - max(t0 - t, t - t1, 0) / ELBOW_BLEND, 0), 1)
        w = w * w * (3 - 2 * w)
        angle, hold = angle + (deg - angle) * w, hold + (1 - hold) * w
    return angle, hold


class ArmOptions(BaseModel):
    enabled: bool = False
    twist_bones: bool = True
    wrist_travel_mm: float = Field(default=45, ge=0, le=45, allow_inf_nan=False)
    correct_from_wrist: bool = False
    # Player-chosen elbow swivel about the shoulder-wrist line; positive moves it outward.
    elbow_deg: float = Field(default=0, ge=-90, le=90, allow_inf_nan=False)
    elbow_ranges: list[ElbowRange] = Field(default_factory=list, max_length=32)
    first_person: bool = False
    strength: float = Field(default=1.0, ge=0, le=1, allow_inf_nan=False)
    shoulder: float = Field(default=0.35, ge=0, le=1, allow_inf_nan=False)
    forearm: int | None = None
    skip: list[Literal["clavicle", "deltoid"]] = []


def estimate(hand, width, height):
    """Wrist position (x right, y up, z toward the camera) in metres, or None.

    Pixels per metre comes from the spread of the 21 landmarks in the image divided by
    the same spread in the metric world landmarks, which cancels foreshortening. The
    distance to the camera then follows from an assumed field of view.
    """
    if not hand or not hand.get("image") or not hand.get("world"):
        return None
    img = np.asarray(hand["image"], float)[:, :2] * [width, height]
    world = np.asarray(hand["world"], float)[:, :2]
    spread = np.sqrt(((world - world.mean(axis=0)) ** 2).sum(axis=1).mean())
    pixels = np.sqrt(((img - img.mean(axis=0)) ** 2).sum(axis=1).mean())
    if spread < 1e-4 or pixels < 1e-3 or not np.isfinite(pixels / spread):
        return None
    scale = pixels / spread
    focal = (width / 2) / math.tan(FOV / 2)
    u, v = img[0]
    x = (u - width / 2) / scale
    y = -(v - height / 2) / scale
    out = [x, y, -focal / scale]
    return out if np.isfinite(out).all() else None


def hand_length(hand):
    """Wrist to middle-finger knuckle in the metric world landmarks."""
    w = np.asarray(hand["world"], float)
    return float(np.linalg.norm(w[9] - w[0]))


def arc(a, b):
    """Shortest rotation matrix taking unit vector a to unit vector b."""
    c = float(np.clip(a @ b, -1, 1))
    if c > 1 - 1e-12:
        return np.eye(3)
    if c < -1 + 1e-9:
        axis = np.cross(a, [1, 0, 0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0, 1, 0])
        return R.from_rotvec(math.pi * axis / np.linalg.norm(axis)).as_matrix()
    axis = np.cross(a, b)
    return R.from_rotvec(axis / np.linalg.norm(axis) * math.acos(c)).as_matrix()


def limited_arc(a, b, limit):
    """Rotation from a toward b, at most ``limit`` radians."""
    full = R.from_matrix(arc(a, b))
    angle = full.magnitude()
    if angle <= limit or angle < 1e-12:
        return full.as_matrix()
    return R.from_rotvec(full.as_rotvec() * (limit / angle)).as_matrix()


def frame(axis, normal):
    """Right-handed basis with x=axis and z=normal (they are perpendicular)."""
    z = normal / np.linalg.norm(normal)
    y = np.cross(z, axis)
    y /= np.linalg.norm(y)
    return np.column_stack((np.cross(y, z), y, z))


def unit(v):
    n = np.linalg.norm(v)
    if n < 1e-12:
        raise ValueError("Degenerate bone")
    return v / n


def reach(l1, l2, angle):
    return math.sqrt(l1 * l1 + l2 * l2 - 2 * l1 * l2 * math.cos(angle))


@dataclass
class BendHistory:
    """Per continuous run, in world space."""
    time: float = 0.0
    pole: np.ndarray | None = None


class TwistSegment:
    """Off-chain skin helpers along one straight rest-pose segment."""

    def __init__(self, r, start, end, protected):
        self.end = end
        self.helpers = {}
        self.previous = None
        origin = r.world[start][:3, 3]
        segment = r.world[end][:3, 3] - origin
        axis = unit(segment)
        self.axis = rigmod.orientation(r.world[start]).T @ axis
        self.end_axis = rigmod.orientation(r.world[end]).T @ axis
        self.end_rest = R.from_matrix(rigmod.orientation(r.local[end]))
        for node in r.nodes[start].get("children", []):
            if node in protected or "twist" not in r.nodes[node].get("name", "").lower():
                continue
            fraction = (r.world[node][:3, 3] - origin) @ segment / (segment @ segment)
            if 0 < fraction < 1:
                rest = R.from_matrix(rigmod.orientation(r.local[node]))
                self.helpers[node] = (fraction, rest)

    def apply(self, q, end_rotation):
        # Rest-relative endpoint motion in its own rest axes. Project the
        # quaternion vector onto the bone, leaving swing at the end joint.
        rel = (self.end_rest.inv() * end_rotation).as_quat()
        along = rel[:3] @ self.end_axis
        previous = self.previous if self.previous is not None else 0.0
        angle = previous
        if math.hypot(along, rel[3]) > 1e-8:
            raw = 2 * math.atan2(along, rel[3])
            # Unwrap BEFORE multiplying by t; otherwise 179 -> -179 produces
            # a spurious 120 degree jump at a one-third helper.
            angle += math.remainder(raw - previous, math.tau)
        self.previous = angle
        for node, (fraction, rest) in self.helpers.items():
            roll = R.from_rotvec(self.axis * (fraction * angle))
            q[node] = (roll * rest).as_quat()


class ArmPlan:
    """Rest-pose analysis of one side's arm and how the hand is attached to it."""

    def __init__(self, r, mapping, side, forearm=None, skip=()):
        self.r = r
        self.side = side
        self.share = 0.0
        rows = {a["role"]: a for a in r.arm(side)}
        up, fore = rows["upperarm"], rows["forearm"]
        problems = []
        if "wrist" not in mapping:
            problems.append("손목(wrist) 본이 매핑되지 않았습니다")
        if up["id"] is None:
            problems.append("상완(upper arm) 본을 찾지 못했습니다")
        fore_id = (
            forearm if forearm is not None else (fore["id"] or fore.get("suggested"))
        )
        if fore_id is not None and up["id"] is not None:
            if up["id"] not in r.chain(fore_id)[:-1]:
                raise AppError(
                    issue(
                        "ARM_FOREARM_NOT_CHILD",
                        f"선택한 전완 '{r.info[fore_id]['name']}'이(가) 상완 '{r.info[up['id']]['name']}'의 자식이 아닙니다.",
                        "팔·어깨 구조 > 전완",
                        "상완 아래에 있는 전완 본을 고르세요. 손 쪽 '.001' 본은 손 가지로 따로 처리됩니다.",
                        "fingers_only",
                        forearm=fore_id,
                    )
                )
        elif fore_id is None:
            problems.append("전완(forearm) 본을 찾지 못했습니다")
        if problems:
            raise AppError(
                issue(
                    "ARM_ROLES_MISSING",
                    "팔 추적에 필요한 본이 없습니다: " + ", ".join(problems) + ".",
                    "팔·어깨 구조",
                    "팔 추적을 끄면 손가락만 출력합니다. 또는 본 이름을 clavicle/upper_arm/forearm 형태로 맞추세요.",
                    "fingers_only",
                )
            )
        self.ids = {
            role: rows[role]["id"]
            for role in ("clavicle", "deltoid")
            if rows[role]["id"] is not None and role not in skip
        }
        self.ids["upperarm"] = up["id"]
        self.ids["forearm"] = fore_id
        # Keep the chain in hierarchy order and make sure each is below the previous.
        order = [
            k for k in ("clavicle", "deltoid", "upperarm", "forearm") if k in self.ids
        ]
        self.order = []
        for k in order:
            i = self.ids[k]
            if self.order and self.ids[self.order[-1]] not in r.chain(i)[:-1]:
                continue  # a bone off the chain (e.g. other side) is ignored
            self.order.append(k)
        self.wrist = mapping["wrist"]
        path = r.chain(self.wrist)
        above = set(r.chain(self.ids["forearm"]))
        self.under = self.ids["forearm"] in path[:-1]
        self.branch = None
        if not self.under:
            self.branch = next((n for n in path if n not in above), None)
        self.rot0 = {i: rigmod.orientation(r.world[i]) for i in self.nodes()}
        self.pos0 = {i: r.world[i][:3, 3].copy() for i in self.nodes() + [self.wrist]}
        self.a = self.pos0[self.ids["upperarm"]]
        self.e = self.pos0[self.ids["forearm"]]
        self.w = self.pos0[self.wrist]
        self.l1 = float(np.linalg.norm(self.e - self.a))
        self.l2 = float(np.linalg.norm(self.w - self.e))
        if self.l1 < 1e-9 or self.l2 < 1e-9:
            raise AppError(
                issue(
                    "ARM_ROLES_MISSING",
                    "상완 또는 전완 길이가 0입니다.",
                    "팔·어깨 구조",
                    "본 위치가 서로 달라야 합니다. 팔 추적을 끄고 손가락만 출력할 수도 있습니다.",
                    "fingers_only",
                )
            )
        tip = None
        kids = [
            c
            for c in r.nodes[self.ids["forearm"]].get("children", [])
            if c != self.wrist
        ]
        if kids:
            tip = min(
                (r.world[c][:3, 3] for c in kids),
                key=lambda p: np.linalg.norm(p - self.w),
            )
        gap = (
            0.0
            if self.under
            else (None if tip is None else float(np.linalg.norm(tip - self.w)))
        )
        self.alignment = {
            "hand_under_arm": self.under,
            "branch_root": self.branch,
            "branch_root_name": None
            if self.branch is None
            else r.info[self.branch]["name"],
            "tip_to_wrist_gap": gap,
            "arm_length": self.l1 + self.l2,
            "aligned": gap is not None and gap <= 0.02 * (self.l1 + self.l2),
        }
        self.reach_min = reach(self.l1, self.l2, ELBOW_MIN)
        self.reach_max = max(
            reach(self.l1, self.l2, ELBOW_MAX), np.linalg.norm(self.w - self.a)
        )
        straight = self.w - self.a
        rest = self.e - self.a
        perp = rest - straight * (rest @ straight) / (straight @ straight)
        if np.linalg.norm(perp) < 1e-4 * self.l1:
            perp = (
                np.cross(straight, [0, 0, 1])
                if abs(unit(straight)[2]) < 0.9
                else np.cross(straight, [0, 1, 0])
            )
            perp = np.cross(perp, straight)
        self.pole = unit(perp)
        self.axes0 = unit(straight)
        self.normal0 = unit(np.cross(self.axes0, self.pole))
        self.wrist_rest = R.from_matrix(rigmod.orientation(r.local[self.wrist]))
        wrist_world = rigmod.orientation(r.world[self.wrist])
        self.wrist_parent_rotation = wrist_world @ self.wrist_rest.as_matrix().T
        middle = mapping.get("middle1")
        direction = (
            r.world[middle][:3, 3] - self.w if middle is not None else self.w - self.e
        )
        self.palm_axis = wrist_world.T @ unit(direction)
        self.view_right, self.view_up, self.view_forward = self.body_axes()

    def body_axes(self):
        """Anatomical frame from the rig, with an arm-only fallback."""
        r = self.r

        def landmark(pattern):
            return next(
                (
                    r.world[n["id"]][:3, 3]
                    for n in r.info
                    if re.search(pattern, n["name"], re.IGNORECASE)
                ),
                None,
            )

        other_side = "Left" if self.side == "Right" else "Right"
        other_shoulder = next(
            row["id"] for row in r.arm(other_side) if row["role"] == "upperarm"
        )
        other_wrist = r.auto(other_side).get("wrist")
        head = landmark(r"(?:^|[ _.:-])head(?=$|[ _.:-])")
        if head is None:
            head = landmark(r"(?:^|[ _.:-])neck(?=$|[ _.:-])")
        hips = landmark(r"(?:^|[ _.:-])(?:pelvis|hips)(?=$|[ _.:-])")
        world_up = np.array([0.0, 1.0, 0.0])
        torso = head - hips if head is not None and hips is not None else None
        torso_up = (
            unit(torso)
            if torso is not None and np.linalg.norm(torso) > 1e-8
            else world_up
        )
        sign = 1 if self.side == "Right" else -1
        right = None
        if other_shoulder is not None:
            right = sign * (self.a - r.world[other_shoulder][:3, 3])
        if (
            (right is None or np.linalg.norm(right) < 1e-8)
            and other_wrist is not None
            and other_wrist != self.wrist
        ):
            right = sign * (self.w - r.world[other_wrist][:3, 3])
        body_center = hips if hips is not None else head
        if right is None and body_center is not None:
            lateral = self.a - body_center
            right = sign * (lateral - torso_up * np.dot(lateral, torso_up))
        if right is not None and np.linalg.norm(right) > 1e-8:
            right = unit(right)
            if body_center is not None:
                forward = np.cross(torso_up, right)
            else:
                forward = self.w - self.a
                if other_shoulder is not None and other_wrist is not None:
                    forward = (
                        forward
                        + r.world[other_wrist][:3, 3]
                        - r.world[other_shoulder][:3, 3]
                    )
                forward -= right * np.dot(forward, right)
                if (
                    np.linalg.norm(forward) < 1e-8
                    or np.dot(unit(forward), world_up) < -0.9
                ):
                    forward = np.cross(world_up, right)
            if np.linalg.norm(forward) > 1e-8:
                forward = unit(forward)
                return right, unit(np.cross(right, forward)), forward
        forward = self.axes0 - world_up * np.dot(self.axes0, world_up)
        forward = (
            unit(forward)
            if np.linalg.norm(forward) > 1e-8
            else np.array([0.0, 0.0, -1.0])
        )
        return unit(np.cross(forward, world_up)), world_up, forward

    def first_person_target(self, displacement):
        """Anchor tracked motion at a bent, forward-reaching stance."""
        length = self.l1 + self.l2
        outward = self.view_right if self.side == "Right" else -self.view_right
        anchor = self.a + length * (
            0.87 * self.view_forward + 0.23 * self.view_up + 0.035 * outward
        )
        # Compress large depth estimates smoothly instead of snapping at a box edge.
        limits = length * np.array([0.24, 0.085, 0.10])
        x, y, z = limits * np.tanh(displacement / limits)
        target = anchor + x * self.view_right + y * self.view_up - z * self.view_forward
        return target, anchor, -self.view_up + 0.25 * outward

    def parent_world(self, arm_rotations):
        """World rotation of the wrist's parent once the arm tracks in ``arm_rotations`` apply."""
        parent = R.identity()
        for n in self.r.chain(self.wrist)[:-1]:
            local = arm_rotations.get(n)
            parent *= (
                R.from_quat(local)
                if local is not None
                else R.from_matrix(rigmod.orientation(self.r.local[n]))
            )
        return parent

    def hold_world_orientation(self, rotation, arm_rotations, parent=None):
        """Re-express a wrist rotation given under the rest parent so it keeps the same
        world orientation under the animated parent (the forearm swings, the hand does not
        follow it unless the video says so)."""
        rest_parent = R.from_matrix(self.wrist_parent_rotation)
        if parent is None:
            parent = self.parent_world(arm_rotations)
        return parent.inv() * rest_parent * rotation

    def first_person_wrist(self, rotation, arm_rotations):
        parent = self.parent_world(arm_rotations)
        direction = (parent * rotation).apply(self.palm_axis)
        downward = np.dot(direction, self.view_up)
        limit = -0.60
        if downward >= limit:
            return rotation
        horizontal = direction - downward * self.view_up
        horizontal = (
            unit(horizontal) if np.linalg.norm(horizontal) > 1e-8 else self.view_forward
        )
        safe = math.sqrt(1 - limit**2) * horizontal + limit * self.view_up
        return parent.inv() * R.from_matrix(arc(direction, safe)) * parent * rotation

    def nodes(self):
        out = [self.ids[k] for k in self.order]
        return out + ([self.branch] if self.branch is not None else [])

    def twist_segments(self, mapping):
        # Never animate an ancestor of a driven node as a skin-only helper.
        protected = {n for end in self.nodes() + list(mapping.values()) for n in self.r.chain(end)}
        fore = self.ids["forearm"]
        segments = [
            TwistSegment(self.r, self.ids["upperarm"], fore, protected),
            TwistSegment(self.r, fore, self.wrist, protected),
        ]
        return [s for s in segments if s.helpers]

    def roles(self):
        return self.order + ([ROLE_OF_BRANCH] if self.branch is not None else [])

    def finger_length(self, m):
        for role in ("middle1", "index1", "ring1"):
            if role in m:
                return float(np.linalg.norm(self.r.world[m[role]][:3, 3] - self.w))
        return 0.12 * (self.l1 + self.l2)

    def solve(
        self,
        target,
        hand_direction=None,
        correction_strength=1.0,
        *,
        anchor=None,
        pole=None,
        shoulder_wish=None,
        history=None,
        time=0.0,
        pose=None,
        reach_only=False,
        elbow_deg=0.0,
    ):
        """Local transforms for a wrist target in rig world space.

        Returns ({node: local quaternion}, translation of the branch root or None,
        reached wrist position, whether the target had to be limited).
        """
        r = self.r
        o = self.order
        delta = {}
        pos = {n: self.pos0[n].copy() for n in self.pos0}
        wish = target - (self.w if anchor is None else anchor)
        if shoulder_wish is not None:
            wish = shoulder_wish
        # Shoulder share: clavicle then deltoid lean toward the target.
        want = self.a + wish * self.share
        q_prev = np.eye(3)
        for role, cap in (("clavicle", CLAVICLE_LIMIT), ("deltoid", DELTOID_LIMIT)):
            if role not in o:
                continue
            n = self.ids[role]
            origin = pos[n]
            va, vb = pos[self.ids["upperarm"]] - origin, want - origin
            step = np.eye(3)
            if self.share and min(np.linalg.norm(va), np.linalg.norm(vb)) > 1e-9:
                rv = R.from_matrix(arc(unit(va), unit(vb))).as_rotvec() * 0.5
                angle = np.linalg.norm(rv)
                if angle > cap:
                    rv *= cap / angle
                step = R.from_rotvec(rv).as_matrix()
            delta[n] = step @ q_prev
            q_prev = delta[n]
            for k in [self.ids[x] for x in o[o.index(role) + 1 :]] + [self.wrist]:
                pos[k] = origin + step @ (pos[k] - origin)
        a = pos[self.ids["upperarm"]]
        v = target - a
        dist = float(np.linalg.norm(v))
        limited = False
        lo, hi = self.reach_min, self.reach_max
        if dist < 1e-9:
            v, dist = self.axes0 * lo, lo
            limited = True
        u1 = v / dist
        # Joint range: the upper arm may not swing further than SWING_LIMIT from rest.
        cap = limited_arc(self.axes0, u1, SWING_LIMIT)
        capped = cap @ self.axes0
        if np.linalg.norm(capped - u1) > 1e-6:
            u1, limited = capped, True
        if dist > hi or dist < lo:
            dist, limited = min(max(dist, lo), hi), True
        t = a + u1 * dist
        if reach_only:
            return None, None, t, limited
        swing = arc(self.axes0, u1)
        p1 = swing @ self.pole
        n1 = swing @ self.normal0
        if pole is not None:
            projected = pole - u1 * np.dot(pole, u1)
            if np.linalg.norm(projected) > 1e-8:
                p1 = unit(projected)
                n1 = unit(np.cross(u1, p1))
        if hand_direction is not None:
            # An elbow opposite the palm's lateral direction lets the forearm
            # point toward the hand while keeping the wrist target and lengths.
            opposite = -hand_direction + u1 * np.dot(hand_direction, u1)
            weight = np.linalg.norm(opposite)
            if weight > 1e-6:
                lateral = np.dot(opposite, n1)
                if history is not None:
                    angle = POLE_ADJUST_LIMIT * 0.18 * lateral
                elif pole is None:
                    angle = math.atan2(lateral, np.dot(opposite, p1))
                    angle = (
                        np.clip(angle, -POLE_ADJUST_LIMIT, POLE_ADJUST_LIMIT) * weight
                    )
                else:
                    # A continuous bias avoids a pole flip when the palm crosses
                    # the opposite side of the elbow plane.
                    angle = POLE_ADJUST_LIMIT * 0.55 * lateral
                swing_elbow = R.from_rotvec(u1 * angle * correction_strength)
                p1, n1 = swing_elbow.apply([p1, n1])
        if history is not None:
            # Carry the last bend into the current wrist plane. Interpolate
            # signed twist around the reach axis, even for opposite poles.
            if history.pole is not None:
                prev = history.pole - u1 * (history.pole @ u1)
                if np.linalg.norm(prev) > 1e-8:
                    twist = math.atan2(prev @ n1, prev @ p1)
                    extension = np.clip((dist / hi - 0.92) / 0.08, 0, 1)
                    dt = max(0, time - history.time)
                    gain = -math.expm1(-dt / (0.085 + 0.20 * extension**2))
                    remaining = twist - np.clip(twist * gain, -4 * dt, 4 * dt)
                    p1, n1 = R.from_rotvec(u1 * remaining).apply([p1, n1])
            history.pole, history.time = p1, time
        if elbow_deg:
            # After the history, which must keep following the unadjusted bend.
            # "Outward" is defined for a forward reach with the elbow down, so the
            # sign stays stable while the pole moves. The wrist does not move.
            outward = self.view_right if self.side == "Right" else -self.view_right
            sign = 1 if np.cross(self.view_forward, -self.view_up) @ outward > 0 else -1
            p1, n1 = R.from_rotvec(u1 * sign * elbow_deg, degrees=True).apply([p1, n1])
        along = (self.l1**2 - self.l2**2 + dist**2) / (2 * dist)
        height = math.sqrt(max(self.l1**2 - along**2, 0))
        elbow = a + u1 * along + p1 * height
        up_axis0 = unit(self.e - self.a)
        f_up0 = frame(up_axis0, self.normal0)
        q_up = frame(unit(elbow - a), n1) @ f_up0.T
        fore_axis0 = unit(self.w - self.e)
        q_fore = frame(unit(t - elbow), n1) @ frame(fore_axis0, self.normal0).T
        delta[self.ids["upperarm"]] = q_up
        delta[self.ids["forearm"]] = q_fore
        if pose is not None:
            pose.update(delta=delta, shoulder=a, elbow=elbow, tip=t, pos=pos)
        out, translation = self.transforms(delta, t)
        return out, translation, t, limited

    def transforms(self, delta, t):
        """Convert world changes to local channels, including detached hands."""
        r, o = self.r, self.order
        q_fore = delta[self.ids["forearm"]]
        out = {}
        for n in [self.ids[k] for k in o]:
            parent = r.parents.get(n)
            par_rot = np.eye(3)
            if parent is not None:
                near = next(
                    (c for c in r.chain(parent)[::-1] if c in delta),
                    None,
                )
                par_rot = (delta[near] if near is not None else np.eye(3)) @ (
                    rigmod.orientation(r.world[parent])
                )
            rot = delta[n] @ self.rot0[n]
            out[n] = R.from_matrix(par_rot.T @ rot).as_quat()
        translation = None
        if self.branch is not None:
            b = self.branch
            rot = q_fore @ self.rot0[b]
            parent = r.parents.get(b)
            mpar = r.world[parent] if parent is not None else np.eye(4)
            place = t + q_fore @ (r.world[b][:3, 3] - self.w)
            translation = (np.linalg.inv(mpar) @ np.append(place, 1))[:3]
            out[b] = R.from_matrix(rigmod.orientation(mpar).T @ rot).as_quat()
        return out, translation

    def swing_assist(self, pose, turn, previous, dt, travel):
        """Change the reach ray and elbow flexion within a small wrist sphere.

        In the elbow plane, changing reach length changes the angle between
        forearm and reach ray. Perpendicular travel tilts the ray itself.
        Use both instead of trying to express every swing as pronation.
        """
        a, e, t = pose["shoulder"], pose["elbow"], pose["tip"]
        u, f = unit(t - a), unit(t - e)
        d = np.linalg.norm(t - a)
        pole = e - a - u * ((e - a) @ u)
        height = np.linalg.norm(pole)
        if height < 1e-8 or travel == 0:
            return a, t, R.identity(), R.identity(), np.zeros(3)
        pole /= height
        normal = np.cross(u, pole)
        # First-order direction of the requested bend, excluding axial roll.
        rv = turn.as_rotvec()
        lateral = np.cross(rv, f)
        amount = np.linalg.norm(lateral)
        weight = min(1, amount / math.radians(60))
        budget = travel * weight
        # Choose the most useful bend plane before taking the derivative.
        # d(forearm direction)/d(reach) has a radial term from the cosine
        # rule and two tangential terms from transporting the bend plane.
        goal = turn.apply(f)
        swivel = math.atan2(-goal @ normal, -goal @ pole)
        cap = math.radians(wristfix.SWIVEL_LIMIT)
        swivel = np.clip(swivel, -cap, cap)
        plane = R.from_rotvec(u * swivel).apply(pole)
        cosine, sine = f @ u, height / self.l2
        radial = min(4, (d - self.l2 * cosine) / height)
        gradient = cosine * (goal - u * (goal @ u)) + sine * plane * (goal @ u)
        gradient += u * radial * ((sine * u + cosine * plane) @ goal)
        direction = gradient / max(1e-8, np.linalg.norm(gradient))
        offset = budget * direction
        if previous is not None:
            change = offset - previous
            offset = previous + change * min(1, ASSIST_SPEED * dt / max(np.linalg.norm(change), 1e-9))
        rotation = np.zeros(3)
        if "clavicle" in self.order and self.share:
            n = self.ids["clavicle"]
            axis = a - pose["pos"][n]
            if np.linalg.norm(axis) > 1e-9:
                axis = unit(axis)
                # Move the socket opposite the hand to increase the leverage.
                rotation = np.cross(offset, axis) * (SHOULDER_ASSIST / WRIST_TRAVEL)
                room = max(0, CLAVICLE_LIMIT - R.from_matrix(pose["delta"][n]).magnitude())
                rotation *= min(1, self.share / 0.35, room / max(np.linalg.norm(rotation), 1e-9))
        origin = pose["pos"][self.ids["clavicle"]] if "clavicle" in self.order else a

        def project(scale):
            shoulder = R.from_rotvec(rotation * scale)
            socket = origin + shoulder.apply(a - origin)
            ray = t + offset * scale - socket
            distance = np.linalg.norm(ray)
            length = max(distance, self.reach_min)
            # Ease the extra extension before the straight-arm singularity.
            start = max(d, 0.95 * self.reach_max)
            if length > start:
                room = self.reach_max - start
                length = start + room * math.tanh((length - start) / max(room, 1e-9))
            direction = ray / distance if distance > 1e-9 else u
            v = limited_arc(self.axes0, direction, SWING_LIMIT) @ self.axes0
            return shoulder, socket, v, length, socket + v * length

        shoulder, socket, v, length, tip = project(1)
        if np.linalg.norm(tip - t) > travel + 1e-10:
            # Back off continuously when a joint cap would push the hand
            # outside its allowed travel. Zero is the original solved pose.
            lo, hi = 0.0, 1.0
            for _ in range(10):
                mid = (lo + hi) / 2
                if np.linalg.norm(project(mid)[-1] - t) <= travel:
                    lo = mid
                else:
                    hi = mid
            shoulder, socket, v, length, tip = project(lo)
            offset *= lo
        if "clavicle" in self.order and self.share:
            for role in self.order[:self.order.index("upperarm")]:
                node = self.ids[role]
                pose["delta"][node] = shoulder.as_matrix() @ pose["delta"][node]
        transport = R.from_matrix(arc(u, v))
        along = (self.l1**2 - self.l2**2 + length**2) / (2 * length)
        h = math.sqrt(max(0, self.l1**2 - along**2))
        new_upper = v * along + transport.apply(pole) * h
        upper = R.from_matrix(arc(transport.apply(unit(e-a)), unit(new_upper))) * transport
        fore = R.from_matrix(arc(transport.apply(f), unit(v * length - new_upper))) * transport
        return socket, tip, upper, fore, offset

    def share_correction(self, fix, pose, rotation, parent, previous, dt, distribute=False, travel=WRIST_TRAVEL, roll_range=None, hold_elbow=0.0):
        a, e, t = pose["shoulder"], pose["elbow"], pose["tip"]
        delta = pose["delta"]
        fore = self.ids["forearm"]
        # A detached wrist with no intermediate root has no animated parent.
        # Measure it relative to the virtual forearm, then fold the result back.
        if self.branch == self.wrist:
            virtual = R.from_matrix(delta[fore]) * parent
            rotation = virtual.inv() * parent * rotation
            parent = virtual
        socket, tip, upper, fore_turn, offset = self.swing_assist(
            pose, fix.delta, None if previous is None else previous[3], dt, travel,
        )
        # Elbow bend direction before and after the swing assist, seen across the body.
        outward = self.view_right if self.side == "Right" else -self.view_right
        def bend_of(vector, axis):
            flat = vector - axis * (vector @ axis)
            length = np.linalg.norm(flat)
            return flat / length if length > 1e-9 else np.zeros(3)
        solved = bend_of(e - a, unit(t - a))
        reach_axis = unit(tip - socket)
        elbow = (bend_of(upper.apply(e - a), reach_axis), outward, min(0.0, float(solved @ outward)))
        local, held, swing, move, state = fix.share(
            rotation, parent, reach_axis, unit(t - e),
            None if previous is None else previous[:3], dt, fore_turn, distribute, roll_range, elbow, hold_elbow,
        )
        if "clavicle" in self.order and self.share:
            n = self.ids["clavicle"]
            axis = socket - pose["pos"][n]
            # Axial rotation leaves the shoulder socket fixed. Propagate it
            # through any deltoid, then solve upper arm in the new parent.
            if np.linalg.norm(axis) > 1e-9:
                amount = state[0]
                weight = min(1, self.share / 0.35) * (np.linalg.norm(t-a) / self.reach_max)**2
                angle = math.radians(amount) * CLAVICLE_ASSIST * weight
                room = max(0, CLAVICLE_LIMIT - R.from_matrix(delta[n]).magnitude())
                assist = R.from_rotvec(unit(axis) * np.clip(angle, -room, room)).as_matrix()
                for role in self.order[:self.order.index("upperarm")]:
                    node = self.ids[role]
                    delta[node] = assist @ delta[node]
        up = self.ids["upperarm"]
        delta[up] = (swing * upper).as_matrix() @ delta[up]
        delta[fore] = move.as_matrix() @ delta[fore]
        q, tr = self.transforms(delta, tip)
        applied = move * parent * local * (parent * rotation).inv()
        pose["applied"] = np.degrees(applied.magnitude())
        pose["error"] = np.degrees((applied * fix.delta.inv()).magnitude())
        pose["travel"] = np.linalg.norm(tip - t) * 1000
        if self.branch == self.wrist:
            # The combined channel also contains the forearm's world swing.
            # Skin helpers need the local wrist motion before that fold.
            pose["virtual_wrist"] = local
            local = self.parent_world(q).inv() * move * parent * local
        return q, tr, local, held, (*state, offset)

    def rest(self):
        out = {}
        for n in self.nodes():
            out[n] = R.from_matrix(rigmod.orientation(self.r.local[n])).as_quat()
        translation = None
        if self.branch is not None:
            translation = self.r.local[self.branch][:3, 3].copy()
        return out, translation


def fill(values, times):
    """Linear fill of gaps up to 80 ms (same rule as the finger rotations)."""
    values = values.copy()
    n = len(values)
    i = 0
    while i < n:
        if np.isfinite(values[i]).all():
            i += 1
            continue
        left = i - 1
        while i < n and not np.isfinite(values[i]).all():
            i += 1
        if left >= 0 and i < n and times[i] - times[left + 1] <= GAP_LIMIT:
            for j in range(left + 1, i):
                t = (times[j] - times[left]) / (times[i] - times[left])
                values[j] = values[left] * (1 - t) + values[i] * t
    return values


def smooth(values, times, amount, extra_seconds=0.0):
    """Zero-phase Gaussian smoothing of each continuous run of valid samples."""
    ok = np.isfinite(values).all(axis=1)
    dt = np.median(np.diff(times)) if len(times) > 1 else 1 / 30
    sigma = (0.070 + 0.15 * amount + extra_seconds) / max(dt, 1e-6)
    out = values.copy()
    i = 0
    while i < len(values):
        if not ok[i]:
            i += 1
            continue
        j = i
        while j < len(values) and ok[j]:
            j += 1
        out[i:j] = gaussian_filter1d(values[i:j], sigma, axis=0, mode="nearest")
        i = j
    return out


def shoulder_motion(plan, positions, times, first_person, shift, smoothing):
    """Ease in shoulder travel at long reaches or when lifting the hand."""
    wishes = positions.copy()
    length = plan.l1 + plan.l2
    for i, p in enumerate(positions):
        if not np.isfinite(p).all():
            continue
        target, anchor = (plan.first_person_target(p)[:2] if first_person
                          else (plan.w + p, plan.w))
        if shift is not None:
            target = target + shift
        ray = target - plan.a
        reach_ratio = np.linalg.norm(ray) / length
        height = ray @ plan.view_up / length
        x = np.clip(max((reach_ratio - 0.88) / 0.12, (height - 0.24) / 0.10), 0, 1)
        wish = target - anchor
        if first_person:
            # Reach forward even on lateral paths, without swinging the
            # clavicle sideways by the full width of the hand movement.
            wish = 0.2 * wish + ray * max(0, reach_ratio - 0.90) * 0.8
        wishes[i] = wish * x**2 * (3 - 2 * x)
    return smooth(wishes, times, smoothing, extra_seconds=0.0825)


def correction_summary(fix, samples, held):
    """Unsigned local channel changes and composed world turn in degrees."""
    def stats(values):
        return dict(min=float(values.min()), mean=float(values.mean()), max=float(values.max()))

    applied, travel, error, *angles = np.asarray(samples).T
    roles = ("wrist", "forearm", "upperarm", "clavicle", "swivel")
    return {
        "requested": float(np.degrees(fix.delta.magnitude())),
        "applied": stats(applied),
        "direction_error_deg": stats(error),
        "displacement_mm": stats(travel),
        "joints": {role: stats(values) for role, values in zip(roles, angles)},
        "limited": held,
        "kind": "wrist_rotation_limited" if held else None,
    }


@dataclass
class TrackState:
    """History for continuing a single correction in chronological order."""
    has_wrist: bool
    history: BendHistory | None = None
    last: tuple | None = None
    last_wrist: np.ndarray | None = None
    previous_share: tuple | None = None
    previous_time: float = 0.0
    segments: list | None = None
    hemisphere: dict | None = None
    sample_stats: list | None = None
    source: list | None = None
    roll_ranges: dict | None = None
    cancel: object = None  # callable returning True to abandon a preview that a newer request replaced


# Set by the server for a request whose client may give up: every track() call inside it stops.
ABANDONED = contextvars.ContextVar("abandoned", default=None)


class Cancelled(Exception):
    """Raised inside track() when TrackState.cancel() says the result is no longer wanted."""


def track(plan, m, rows, frames, options, smoothing, gap, warnings, tilt=None, wrist_fix=None, shift=None, *, reach_only=False, state=None):
    """Per output sample arm transforms.

    rows: source rows with time and optional position (video metres). A row with
        ``absolute`` set carries wrist rotations that are real world orientations under
        the rest parent (see rig.Solver); they are kept in world space under the IK arm.
    frames: motion.process output frames (time, missing).
    gap: "hold", "rest" or None (missing samples then stay None).
    tilt: 3x3 camera roll/pitch that also turns the estimated hand motion, or None.
    wrist_fix: wristfix.WristFix adding the player's wrist correction under the IK arm.
    shift: world offset (metres) added to every wrist target: the player's position correction.
    """
    absolute = any(row.get("absolute") for row in rows)
    plan.share = options.shoulder
    lengths = [row["hand_length"] for row in rows if row.get("hand_length")]
    hand_len = float(np.median(lengths)) if lengths else None
    start = rows[0]["time"]
    times = np.array([row["time"] - start for row in rows])
    raw = np.array(
        [row.get("position") or [np.nan] * 3 for row in rows],
        float,
    )
    valid = np.isfinite(raw).all(axis=1)
    if not valid.any():
        warnings.append("손목 위치를 추정할 수 없어 팔은 정지 자세로 출력합니다")
        positions = np.full((len(rows), 3), np.nan)
    else:
        anchor = np.median(raw[valid][:5], axis=0)
        k = plan.finger_length(m) / hand_len if hand_len else (plan.l1 + plan.l2) / 0.55
        rel = raw - anchor
        if tilt is not None:
            rel = rel @ np.asarray(tilt, float).T
        # (x right, y up, z toward the camera) of the video map onto rig world X, Y, Z.
        wish = rel * k * options.strength
        positions = fill(wish, times)
        positions = smooth(positions, times, smoothing)
    shoulders = shoulder_motion(
        plan, positions, times, options.first_person and options.strength > 0,
        shift, smoothing,
    )
    if state is None:
        state = TrackState(any("wrist" in (f.get("rotations") or {}) for f in frames))
    history = state.history or BendHistory()
    travel = min(options.wrist_travel_mm / 1000, 0.14 * (plan.l1 + plan.l2))
    if shift is not None and np.any(shift) and "wrist_travel_mm" not in options.model_fields_set:
        travel = 0.0
    rest_q, rest_t = plan.rest()
    nodes = plan.nodes()
    roles = plan.roles()
    segments = []
    has_wrist = state.has_wrist
    if options.twist_bones and has_wrist and not reach_only:
        if state.segments is None:
            state.segments = plan.twist_segments(m)
        segments = state.segments
        for segment in segments:
            for node, (_, rest) in segment.helpers.items():
                nodes.append(node)
                roles.append(f"twist_{node}")
                rest_q[node] = rest.as_quat()
    if segments and wrist_fix is not None and state.roll_ranges is None:
        # Preview chunks need the same future braking distances as a full solve.
        baseline = [dict(time=f["time"], missing=f["missing"], axes={},
                         rotations=(f.get("rotations") or {}).copy())
                    for f in (state.source or frames)]
        track(plan, m, rows, baseline, options.model_copy(update={"twist_bones": False}),
              smoothing, gap, [], tilt, shift=shift,
              state=TrackState(state.has_wrist, cancel=state.cancel))
        state.roll_ranges = wrist_fix.roll_ranges(baseline)
    # A detached hand may start at the wrist itself. Its position can still
    # come from IK, but the wrist rotation must be emitted in just one track.
    combine_wrist = plan.branch == plan.wrist and has_wrist
    out = []
    last = state.last
    limited = 0
    wrist_limited = 0
    fix_held = 0
    corrections = []
    previous_share = state.previous_share
    previous_time = state.previous_time
    last_wrist = state.last_wrist
    max_gap = 0.0
    # Ranges are given in source frames; a range outside this clip still eases into it.
    numbers = [row.get("frame", i) for i, row in enumerate(rows)]
    frame_time = lambda n: float(np.interp(n, numbers, times)) + min(n - numbers[0], 0) / 30 + max(n - numbers[-1], 0) / 30
    spans = [(frame_time(x.start), frame_time(x.end), x.deg) for x in options.elbow_ranges if x.end >= x.start]
    for frame_ in frames:
        abandoned = state.cancel or ABANDONED.get()
        if abandoned is not None and abandoned():
            raise Cancelled
        if state.sample_stats is not None:
            state.sample_stats.append((False, None, False))
        t = frame_["time"]
        i = int(np.searchsorted(times, t + 1e-10, side="right")) - 1
        i = min(max(i, 0), len(times) - 1)
        p = positions[i]
        shoulder = shoulders[i]
        if (
            i + 1 < len(times)
            and np.isfinite(positions[i + 1]).all()
            and np.isfinite(p).all()
        ):
            f = max(0.0, min(1.0, (t - times[i]) / (times[i + 1] - times[i])))
            p = p * (1 - f) + positions[i + 1] * f
            shoulder = shoulder * (1 - f) + shoulders[i + 1] * f
        if frame_["missing"] or not np.isfinite(p).all():
            history = BendHistory()
            previous_share = None
            if gap != "hold":
                for segment in segments:
                    segment.previous = None
            if gap == "hold":
                item = last
            elif gap == "rest":
                item = (rest_q, rest_t)
            else:
                item = None
            out.append(item)
            continue
        target, anchor, pole = plan.w + p, None, None
        if options.first_person and options.strength:
            target, anchor, pole = plan.first_person_target(p)
        if shift is not None:
            target = target + shift
        if reach_only:
            _, _, tip, _ = plan.solve(target, shoulder_wish=shoulder, reach_only=True)
            max_gap = max(max_gap, float(np.linalg.norm(tip - target)))
            continue
        wrist = (frame_.get("rotations") or {}).get("wrist")
        rotation = None if wrist is None else R.from_quat(wrist)
        direction = None
        if options.correct_from_wrist and options.strength and rotation is not None:
            direction = plan.wrist_parent_rotation @ rotation.apply(plan.palm_axis)
            if pole is not None and np.linalg.norm(target - plan.a) > 1e-9:
                direction = (
                    arc(unit(plan.w - plan.e), unit(target - plan.a)) @ direction
                )
            relative = (plan.wrist_rest.inv() * rotation).as_rotvec()
            angle = np.linalg.norm(relative)
            if angle > WRIST_LIMIT:
                rotation = plan.wrist_rest * R.from_rotvec(
                    relative * WRIST_LIMIT / angle
                )
                wrist_limited += 1
        pose = {} if wrist_fix is not None and rotation is not None else None
        elbow_deg, elbow_hold = elbow_at(options, spans, t)
        q, tr, tip, was = plan.solve(
            target, direction, options.strength, anchor=anchor, pole=pole,
            shoulder_wish=shoulder, history=history, time=t, pose=pose,
            elbow_deg=elbow_deg,
        )
        if rotation is not None:
            parent = plan.parent_world(q)  # once per frame: used by the hold and by the player's correction
            if absolute:
                # Observed orientation: independent of where the forearm swung. The
                # first-person downward limit is skipped, it would rewrite real data.
                rotation = plan.hold_world_orientation(rotation, q, parent)
            else:
                if combine_wrist:
                    rotation = (
                        R.from_quat(q[plan.wrist]) * plan.wrist_rest.inv() * rotation
                    )
                if pole is not None:
                    rotation = plan.first_person_wrist(rotation, q)
            if wrist_fix is not None:
                before, wrist_before = q, rotation
                q, tr, rotation, held, previous_share = plan.share_correction(
                    wrist_fix, pose, rotation, parent, previous_share, max(0, t - previous_time),
                    distribute=bool(segments), travel=travel,
                    roll_range=(state.roll_ranges or {}).get(t),
                    hold_elbow=elbow_hold,
                )
                previous_time = t
                fix_held += held
                angles = []
                for role in ("forearm", "upperarm", "clavicle"):
                    n = plan.ids.get(role)
                    if n in q:
                        change = R.from_quat(q[n]) * R.from_quat(before[n]).inv()
                        angles.append(np.degrees(change.magnitude()))
                    else:
                        angles.append(0.0)
                corrections.append((
                    pose["applied"], pose["travel"], pose["error"],
                    np.degrees((rotation * wrist_before.inv()).magnitude()),
                    *angles, abs(previous_share[0]),
                ))
            q_wrist = rotation.as_quat()
            if np.dot(q_wrist, wrist if last_wrist is None else last_wrist) < 0:
                q_wrist = -q_wrist
            frame_["rotations"]["wrist"] = q_wrist.tolist()
            frame_["axes"]["wrist"] = rotation.as_matrix().T.tolist()
            last_wrist = q_wrist
        for segment in segments:
            if segment.end == plan.wrist:
                end = pose.get("virtual_wrist", rotation) if pose else rotation
            else:
                end = R.from_quat(q[segment.end])
            segment.apply(q, end if end is not None else segment.end_rest)
        if state.sample_stats is not None:
            corrected = wrist_fix is not None and rotation is not None
            state.sample_stats[-1] = (was, corrections[-1] if corrected else None,
                                      held if corrected else False)
        limited += was
        max_gap = max(max_gap, float(np.linalg.norm(tip - target)))
        last = (q, tr)
        out.append(last)
    if reach_only:
        return {"max_reach_error": max_gap}
    if gap == "hold" and any(x is None for x in out):
        first = next((x for x in out if x is not None), (rest_q, rest_t))
        out = [first if x is None else x for x in out]
    # Keep quaternions on one hemisphere so interpolation takes the short way.
    prev = state.hemisphere
    for item in out:
        if item is None:
            continue
        q = item[0]
        for n in nodes:
            if prev is not None and np.dot(q[n], prev[n]) < 0:
                q[n] = -q[n]
        prev = q
    state.history, state.last, state.last_wrist = history, last, last_wrist
    state.previous_share, state.previous_time = previous_share, previous_time
    state.hemisphere = prev
    if limited:
        warnings.append(
            f"팔 도달 범위·관절 한계 때문에 {limited}개 프레임의 손목 위치를 제한했습니다"
        )
    if wrist_limited:
        warnings.append(
            f"손목 가동 범위 때문에 {wrist_limited}개 프레임의 손목 회전을 제한했습니다"
        )
    if fix_held:
        warnings.append(wristfix.describe(fix_held) + ". 카메라 구도(view)와 좌우 반전(mirror)을 확인하세요.")
    return {
        **({"correction": correction_summary(wrist_fix, corrections, fix_held)} if corrections else {}),
        "nodes": [
            {"node": n, "role": r}
            for n, r in zip(nodes, roles)
            if not (combine_wrist and n == plan.wrist)
        ],
        "translation_node": plan.branch,
        "frames": out,
        "limited": limited,
        "max_reach_error": max_gap,
        "alignment": plan.alignment,
        "estimated": True,
    }


def stance(plan, raised, count=1):
    """A ready arm or a lowered off-hand, using the same rig and IK as tracking."""
    target, anchor, pole = plan.first_person_target(np.zeros(3))
    if not raised:
        length = plan.l1 + plan.l2
        outward = plan.view_right if plan.side == "Right" else -plan.view_right
        target = plan.a + length * (
            0.12 * plan.view_forward - 0.90 * plan.view_up + 0.14 * outward
        )
        anchor, pole = target, -plan.view_forward + 0.25 * outward
    q, t, _, _ = plan.solve(target, anchor=anchor, pole=pole)
    return {
        "nodes": [
            {"node": n, "role": role} for n, role in zip(plan.nodes(), plan.roles())
        ],
        "translation_node": plan.branch,
        "frames": [(q, t)] * count,
        "limited": 0,
        "max_reach_error": 0.0,
        "alignment": plan.alignment,
        "estimated": True,
    }


def to_json(arm):
    nodes = [x["node"] for x in arm["nodes"]]
    frames = []
    for item in arm["frames"]:
        if item is None:
            frames.append(None)
            continue
        q, tr = item
        frames.append(
            {
                "q": [np.asarray(q[n]).tolist() for n in nodes],
                "t": None if tr is None else np.asarray(tr).tolist(),
            }
        )
    return {
        "nodes": arm["nodes"],
        **({"correction": arm["correction"]} if "correction" in arm else {}),
        "translation_node": arm["translation_node"],
        "frames": frames,
        "limited": arm["limited"],
        "alignment": arm["alignment"],
        "estimated": True,
    }


def channels(buf, times, arm):
    """glTF channels and samplers for the arm tracks, one keyframe per sample.

    The final sample is repeated at the end time. Returns (channels, samplers).
    """
    channels, samplers = [], []
    items = [x for x in arm["frames"] if x is not None]
    if not items:
        return channels, samplers
    rows = [*arm["frames"], arm["frames"][-1]]
    for n in [x["node"] for x in arm["nodes"]]:
        output = buf.add([np.asarray(row[0][n]).tolist() for row in rows], "VEC4")
        channels.append(
            {"sampler": len(samplers), "target": {"node": n, "path": "rotation"}}
        )
        samplers.append({"input": times, "output": output, "interpolation": "LINEAR"})
    if arm["translation_node"] is not None:
        output = buf.add([np.asarray(row[1]).tolist() for row in rows], "VEC3")
        channels.append(
            {
                "sampler": len(samplers),
                "target": {"node": arm["translation_node"], "path": "translation"},
            }
        )
        samplers.append({"input": times, "output": output, "interpolation": "LINEAR"})
    return channels, samplers


def combined_channels(buf, times, arms):
    out, samplers = [], []
    for arm in arms:
        tracks, inputs = channels(buf, times, arm)
        for track in tracks:
            track["sampler"] += len(samplers)
        out.extend(tracks)
        samplers.extend(inputs)
    return out, samplers
