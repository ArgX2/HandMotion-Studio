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

from src.core import rig as rigmod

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

# Animation weights, not measured joint ranges. Keep roughly a third of a
# small turn at the hand. Recruit the upper arm only for larger turns.
ROLL_SHARE = 0.65
SWIVEL_START = 35.0
SWIVEL_SHARE = 0.20
SWIVEL_LIMIT = 24.0
ROLL_LIMIT = 85.0
SWIVEL_SPEED = 120.0  # degrees / second
ROLL_SPEED = 240.0
# With weighted helpers the forearm can carry more of a manual turn without
# concentrating it at the elbow. These do not change the anatomical windows.
SKIN_SWIVEL_SHARE = 0.30
SKIN_SWIVEL_LIMIT = 30.0
WRIST_TWIST_TARGET = 25.0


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

    def roll_ranges(self, frames):
        """Brake before tracking narrows the future pronation window.

        Work backwards over uncorrected local wrists. The range always
        contains zero. Intersecting with the next reachable interval lets
        the forward solver respect both the speed limit and the wrist cap.
        """
        ranges = {}
        low, high = self.twist_window
        next_time = None
        for f in reversed(frames):
            wrist = (f.get("rotations") or {}).get("wrist")
            if f["missing"] or wrist is None:
                next_time = None
                continue
            t = f["time"]
            raw = self.angles(R.from_quat(wrist))[0]
            base = self.twist_centre + (raw - self.twist_centre + 180) % 360 - 180
            lo = (low - base if base >= low else -SLACK["twist"]) - WRIST_TWIST_TARGET
            hi = (high - base if base <= high else SLACK["twist"]) + WRIST_TWIST_TARGET
            if next_time is not None:
                step = ROLL_SPEED * (next_time - t)
                lo = max(lo, ranges[next_time][0] - step)
                hi = min(hi, ranges[next_time][1] + step)
            ranges[t] = max(lo, -ROLL_LIMIT), min(hi, ROLL_LIMIT)
            next_time = t
        return ranges

    def fit_skin(self, rot, around, bends, relative, fore_axis, swivel,
                 previous, dt, base, lo, hi, preferred, roll_range):
        """Search the reachable rolls. Project each goal in quaternion space.

        With a flexed hand, clipping twist and then retaining the original
        swing can send the palm far from its target. For a chosen twist,
        remove that twist from the goal, project onto the swing plane and
        only then bound flexion and deviation.
        """
        low, high = roll_range or (-ROLL_LIMIT, ROLL_LIMIT)
        if previous is not None:
            low = max(low, previous[1] - ROLL_SPEED * dt)
            high = min(high, previous[1] + ROLL_SPEED * dt)
        rolls = np.linspace(low, high, 1 + max(1, int(np.ceil((high-low)/2))))
        # In wrist coordinates a roll is about +Y. Apply the inverse roll to
        # every candidate goal, broadcasting over swivel rows and roll columns.
        x, y, z, w = relative.as_quat().T[:, :, None]
        c, s = np.cos(np.radians(rolls)/2), np.sin(np.radians(rolls)/2)
        gx, gy, gz, gw = c*x-s*z, c*y-s*w, c*z+s*x, c*w+s*y
        # Bound total pronation and the local contribution independently.
        raw = np.degrees(2*np.arctan2(y, w))
        bottom = np.maximum(lo[0], base[0]+rolls-WRIST_TWIST_TARGET)
        top = np.minimum(hi[0], base[0]+rolls+WRIST_TWIST_TARGET)
        # If tracked motion changes the admissible window faster than roll
        # can follow, preserve the anatomical window and minimise overshoot.
        valid = bottom <= top + 1e-8
        if not valid.any():
            valid = bottom-top <= (bottom-top).min()+1e-8
            top = bottom = np.clip(base[0]+rolls, lo[0], hi[0])
        centre = (bottom+top)/2
        total = centre + (raw-centre+180) % 360 - 180
        # A clipped swing may be closer to the goal with a different twist.
        # Compare the exact decomposition, interval edges and centre.
        twist = np.stack([np.clip(total, bottom, top), *[
            np.broadcast_to(v, total.shape) for v in (bottom, centre, top)
        ]]) - rolls
        ct, st = np.cos(np.radians(twist)/2), np.sin(np.radians(twist)/2)
        sx, sz, sw = gx*ct+gz*st, gz*ct-gx*st, gw*ct+gy*st
        radius = np.hypot(sx, sz)
        scale = np.degrees(2*np.arctan2(radius, abs(sw))) / np.maximum(radius, 1e-12)
        scale = np.where(sw < 0, -scale, scale)
        fx = np.clip(sx*scale, lo[1], hi[1])
        dz = np.clip(sz*scale, lo[2], hi[2])
        # Near a half-turn the projected swing can flip. Also evaluate
        # the tracked swing and a halfway bend.
        fx = np.concatenate((fx, (fx + base[1])/2, np.broadcast_to(base[1], fx.shape)))
        dz = np.concatenate((dz, (dz + base[2])/2, np.broadcast_to(base[2], dz.shape)))
        ct, st, twist = [np.tile(v, (3,1,1)) for v in (ct,st,twist)]
        length = np.hypot(fx, dz)
        k = np.sin(np.radians(length)/2) / np.maximum(length, 1e-12)
        ax, az, aw = fx*k, dz*k, np.cos(np.radians(length)/2)
        qx, qy, qz, qw = ax*ct-az*st, aw*st, az*ct+ax*st, aw*ct
        # Squared chord distances on SO(3), independent of quaternion sign.
        target = 1 - (qx*gx+qy*gy+qz*gz+qw*gw)**2
        a, b, c, d = R.from_matrix(
            self.axes.T @ (self.wrist_rest.inv()*rot).as_matrix() @ self.axes
        ).as_quat()
        local = 1 - (qx*a+qy*b+qz*c+qw*d)**2
        score = 8*target + local + 1e-5*(swivel[:, None]-preferred)**2
        score[:, :, ~valid] = np.inf
        exact = target < 1e-12
        if np.any(exact & np.isfinite(score)):
            score[~exact] = np.inf
        k, i, j = np.unravel_index(np.argmin(score), score.shape)
        chosen = rolls[j]
        move = bends[i] * R.from_rotvec(fore_axis * chosen, degrees=True)
        wrist = self.rotation([twist[k,i,j], fx[k,i,j], dz[k,i,j]])
        return wrist, not exact[k,i,j], around[i], move, (swivel[i], chosen, twist[k,i,j]+chosen)

    def share(self, rot, parent, reach_axis, fore_axis, previous, dt, fore_turn, distribute=False, roll_range=None, elbow=None, hold_elbow=0.0):
        """Choose a bounded elbow swivel and forearm roll, then solve the wrist.

        Evaluate the possible bends together in the anatomical wrist basis.
        Before roll, twist measures the *combined* forearm and hand budget.
        Rolling about Y subtracts that roll from twist and rotates the swing
        components in the XZ plane. Thus roll cannot buy extra pronation.
        """
        base = self.angles(rot)
        c = self.twist_centre
        base[0] = c + (base[0] - c + 180) % 360 - 180
        bounds = np.array([self.twist_window, LIMITS["flexion"], LIMITS["deviation"]])
        lo, hi = bounds.T.copy()
        slack = np.array([SLACK[name] for name in NAMES])
        lo = np.where(base < lo, base - slack, lo)
        hi = np.where(base > hi, base + slack, hi)

        turn = self.delta.as_rotvec(degrees=True)
        twist = turn @ fore_axis
        swivel_share = SKIN_SWIVEL_SHARE if distribute else SWIVEL_SHARE
        assist = np.sign(twist) * max(abs(twist) - SWIVEL_START, 0) * swivel_share
        # The component of swivel perpendicular to the forearm bends the hand.
        bend = reach_axis - fore_axis * (reach_axis @ fore_axis)
        limit = SKIN_SWIVEL_LIMIT if distribute else SWIVEL_LIMIT
        preferred = np.clip(assist + 0.4 * (turn @ bend), -limit, limit)
        swivel = np.r_[np.arange(-limit, limit + 1), preferred]
        if hold_elbow:
            # The player places the elbow: the wrist turn may move it less, or not at all.
            limit *= 1 - hold_elbow
            preferred = float(np.clip(preferred, -limit, limit))
            swivel = np.clip(swivel, -limit, limit)
        if previous is not None:
            last, roll0, accepted = previous
            step = SWIVEL_SPEED * dt
            swivel = np.clip(swivel, last - step, last + step)
            if distribute:
                # Rate limiting usually leaves only a handful of distinct
                # candidates. Retain their original order for tie-breaking.
                swivel = swivel[np.sort(np.unique(swivel, return_index=True)[1])]

        if elbow is not None:
            # (bend direction, body outward, lowest allowed outward part): a wrist
            # turn must not swivel the elbow in towards the body.
            bend_dir, outward, floor = elbow
            # The outward part over the swivel angle is size * cos(angle - peak). Offer the
            # exact boundary too, so a limited elbow moves smoothly, not in 1 degree steps.
            along, across = bend_dir @ outward, np.cross(reach_axis, bend_dir) @ outward
            size, peak = np.hypot(along, across), np.degrees(np.arctan2(across, along))
            if size > abs(floor):
                half = np.degrees(np.arccos(floor / size))
                edges = (np.array([peak - half, peak + half]) + 180) % 360 - 180
                edges = np.clip(edges, -limit, limit)
                if previous is not None:
                    edges = np.clip(edges, last - step, last + step)
                swivel = np.r_[swivel, edges]
            out = R.from_rotvec(swivel[:, None] * reach_axis, degrees=True).apply(bend_dir) @ outward
            ok = out >= floor - 1e-9
            swivel = swivel[ok] if ok.any() else swivel[[np.argmax(out)]]

        world = parent * self.wrist_rest * R.from_matrix(self.axes)
        goal = self.delta * parent * rot * R.from_matrix(self.axes)
        around = R.from_rotvec(swivel[:, None] * reach_axis, degrees=True)
        bends = around * fore_turn
        relative = world.inv() * bends.inv() * goal
        if distribute:
            return self.fit_skin(rot, around, bends, relative, fore_axis,
                                 swivel, previous, dt, base, lo, hi, preferred, roll_range)
        _, y, _, w = relative.as_quat().T
        raw = 2 * np.arctan2(y, w)
        # At the antipode both ends of the twist window may be equally
        # distant. Continue from the last accepted side of the window.
        centre = base[0] if previous is None else accepted
        total = centre + (np.degrees(raw) - centre + 180) % 360 - 180
        swing = relative * R.from_rotvec(-raw[:, None] * [0, 1, 0])
        x, _, z = swing.as_rotvec(degrees=True).T
        # Project the requested world turn, avoiding a ±180° branch cut in
        # measured hand twist when the tracked palm points backwards.
        residual = (bends.inv() * self.delta).as_quat()
        projection = residual[:, :3] @ fore_axis
        optimal = np.degrees(2 * np.arctan2(projection, residual[:, 3]))
        centre = 0 if previous is None else roll0
        optimal = centre + (optimal - centre + 180) % 360 - 180
        swing_weight = min(1, np.linalg.norm(np.cross(turn, fore_axis)) / 55)
        share = ROLL_SHARE + (1 - ROLL_SHARE) * swing_weight
        desired = share * optimal
        # If pronation is exhausted, do not roll the forearm past the
        # accepted turn and force the wrist to counter-rotate it.
        desired = np.clip(desired, share * (lo[0] - base[0]),
                          share * (hi[0] - base[0]))
        desired = np.clip(desired, -ROLL_LIMIT, ROLL_LIMIT)
        # Try smaller rolls as well: a roll can turn flexion into a more
        # restricted deviation. Include zero to preserve feasible hand poses.
        roll = desired[:, None] * np.linspace(0, 1, 9)
        if previous is not None:
            step = ROLL_SPEED * dt
            roll = np.clip(roll, roll0 - step, roll0 + step)
        cos, sin = np.cos(np.radians(roll)), np.sin(np.radians(roll))
        x, z = x[:, None], z[:, None]
        angles = np.stack((np.broadcast_to(total[:, None], roll.shape),
                           x * cos - z * sin, x * sin + z * cos), axis=-1)
        clipped = np.clip(angles, lo, hi)
        excess = np.sum((angles - clipped)**2, axis=-1)
        cost = excess + 0.0001 * (swivel[:, None] - preferred)**2
        cost += 0.00005 * (roll - desired[:, None])**2
        # Minimise the geodesic residual left at the wrist for swings.
        half = np.radians(roll) / 2
        dot = residual[:, 3:4] * np.cos(half) + projection[:, None] * np.sin(half)
        cost += swing_weight**3 * 60 * (1 - dot**2)
        if previous is not None:
            cost += 0.0002 * (swivel[:, None] - last)**2
        feasible = excess <= 1e-16
        if feasible.any():
            cost[~feasible] = np.inf
        i, j = np.unravel_index(np.argmin(cost), cost.shape)
        held = not feasible[i, j]
        chosen = roll[i, j]
        accepted = clipped[i, j, 0]
        move = bends[i] * R.from_rotvec(fore_axis * chosen, degrees=True)
        if held:
            clipped[i, j, 0] -= chosen
            local = self.rotation(clipped[i, j])
        else:
            local = (move * parent).inv() * self.delta * parent * rot
        return local, held, around[i], move, (swivel[i], chosen, accepted)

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
