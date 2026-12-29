"""Rebuild the fingers around a snap from four solved key poses.

Tracking knows the poses before and after a snap but not the 7 ms between them, so the frames in
between are discarded: contact -> load -> land -> settle are taken as robust averages, corrected by a
small least-squares solve (stay near the tracked pose, joint limits, PIP/DIP coupling, thumb and
middle pads touching, no finger through another) and joined with timing made for the motion. The
release is deliberately free of any speed limit. With Options.perform the tracked poses are material,
not the goal: the index stays open, the middle finger winds up and travels the whole way, the arm
stops drifting and the wrist loads and flicks. Without it only finger rotations in the window change.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation as R

from src.arm import fingerfix
from src.core import rig as rigmod

ROLES = [f"{f}{k}" for f in fingerfix.FINGERS for k in (1, 2, 3)]
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
KIND = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
DIP_PER_PIP = 0.67  # usual share, a soft wish only


@dataclass
class Options:
    snap_frames: int = 2  # output frames from the last contact to the palm (a real snap: under 1)
    hold: float = 0.5  # longest rebuilt contact, seconds
    rebound: float = 6.0  # degrees the middle finger springs back after hitting the palm
    perform: bool = True  # stage the snap instead of copying the tracked one
    index_open: tuple = (12.0, 18.0, 10.0)  # degrees the index finger keeps
    tucked: tuple = (88.0, 100.0, 62.0)  # ring and little finger
    reach: tuple = (42.0, 36.0, 24.0)  # middle finger at the release: long, so it has far to travel
    turn: float = 45.0  # degrees the forearm turns to show the thumb side to the camera
    steady: float = 0.85  # share of the tracked arm drift removed around the snap
    wind_up: float = 9.0  # degrees the wrist bends back before the release
    flick: float = 16.0  # degrees it throws forward on it
    pose: float = 1.0  # weights of the solve
    contact: float = 1.0
    coupling: float = 1.0
    collision: float = 1.0


def accessor(doc, blob, index):
    """A view into `blob` (writable when blob is a bytearray)."""
    a = doc["accessors"][index]
    v = doc["bufferViews"][a["bufferView"]]
    kind, width = np.dtype(KIND[a["componentType"]]), WIDTH[a["type"]]
    offset = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.ndarray((a["count"], width), kind, blob, offset, (v.get("byteStride", width * kind.itemsize), kind.itemsize))


def smoothstep(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def mix(a, b, w):
    return R.from_rotvec((b * a.inv()).as_rotvec() * w) * a


def segment_distance(p, q, a, b):
    """Shortest distance between the segments pq and ab."""
    d1, d2, r = q - p, b - a, p - a
    A, E, F = d1 @ d1, d2 @ d2, d2 @ r
    B, C = d1 @ d2, d1 @ r
    den = A * E - B * B
    s = np.clip((B * F - C * E) / den, 0, 1) if den > 1e-9 else 0.0
    t = (B * s + F) / E
    if t < 0 or t > 1:
        t = np.clip(t, 0, 1)
        s = np.clip((B * t - C) / A, 0, 1)
    return float(np.linalg.norm(p + d1 * s - a - d2 * t))


class Hand:
    """Finger geometry of the rig in millimetres, in the frame of the wrist bone."""

    def __init__(self, doc, blob, mapping, side):
        r = rigmod.Rig(doc)
        missing = [role for role in ["wrist", *ROLES] if role not in mapping]
        if missing:
            raise ValueError("The rig has no bone for: " + ", ".join(missing))
        self.fix = fingerfix.FingerFix(r, mapping, side, {f: 1.0 for f in fingerfix.FINGERS})
        lacking = [role for role in ROLES if role != "thumb1" and role not in self.fix.floors]
        if lacking:
            raise ValueError("No hinge could be found for: " + ", ".join(lacking))
        wrist = r.world[mapping["wrist"]]
        self.mm = 1000 * np.cbrt(abs(np.linalg.det(wrist[:3, :3])))
        self.base, self.offset, self.tip, self.radius = {}, {}, {}, {}
        for finger in fingerfix.FINGERS:
            nodes = [mapping[f"{finger}{k}"] for k in (1, 2, 3)]
            if any(r.parents.get(b) != a for a, b in zip(nodes, nodes[1:])):
                raise ValueError(f"The {finger} bones are not a direct chain")
            parent = np.linalg.inv(wrist) @ r.world[r.parents[nodes[0]]]
            self.base[finger] = (R.from_matrix(rigmod.orientation(parent)), parent[:3, 3] * self.mm, r.local[nodes[0]][:3, 3] * self.mm)
            self.offset[finger] = [r.local[n][:3, 3] * self.mm for n in nodes[1:]]
            length = np.linalg.norm(self.offset[finger][1])
            self.tip[finger] = self.offset[finger][1]
            for k in (1, 2, 3):
                self.radius[f"{finger}{k}"] = 0.35 * length
        self.measure(doc, blob, mapping)

    def measure(self, doc, blob, mapping):
        """Finger thickness and tip position from the skinned mesh, when there is one."""
        for node in doc["nodes"]:
            if "skin" not in node or "mesh" not in node:
                continue
            skin = doc["skins"][node["skin"]]
            inverse = accessor(doc, blob, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1).astype(float)
            for part in doc["meshes"][node["mesh"]]["primitives"]:
                a = part["attributes"]
                if "JOINTS_0" not in a or "bufferView" not in doc["accessors"][a["POSITION"]]:
                    continue
                points = accessor(doc, blob, a["POSITION"]).astype(float)
                joints, weights = accessor(doc, blob, a["JOINTS_0"]), accessor(doc, blob, a["WEIGHTS_0"]).astype(float)
                weights = weights / np.maximum(weights.sum(1, keepdims=True), 1e-9)
                owner = joints[np.arange(len(joints)), weights.argmax(1)]
                for role in ROLES:
                    if mapping[role] not in skin["joints"]:
                        continue
                    j = skin["joints"].index(mapping[role])
                    mine = points[(owner == j) & (weights.max(1) > 0.6)]
                    if len(mine) < 30:
                        continue
                    local = (mine @ inverse[j][:3, :3].T + inverse[j][:3, 3]) * self.mm
                    finger, k = role[:-1], int(role[-1])
                    along = self.offset[finger][k - 1] if k < 3 else local.mean(0)
                    along = along / np.linalg.norm(along)
                    reach = local @ along
                    radius = float(np.median(np.linalg.norm(local - np.outer(reach, along), axis=1)))
                    self.radius[role] = radius
                    if k == 3:
                        self.tip[finger] = along * max(float(reach.max()) - radius, radius)

    def place(self, rots):
        """({finger: 4 joint points}, {finger: point on the pad of the fingertip})."""
        chain, pads = {}, {}
        for finger in fingerfix.FINGERS:
            turn, at, first = self.base[finger]
            points = [at + turn.apply(first)]
            for k in (1, 2, 3):
                before = turn
                turn = turn * rots[f"{finger}{k}"]
                step = self.offset[finger][k - 1] if k < 3 else self.tip[finger]
                points.append(points[-1] + turn.apply(step))
            bone = points[3] - points[2]
            axis = before.apply(self.fix.floors[f"{finger}3"][3])
            palmar = np.cross(axis, bone)
            pads[finger] = points[2] + 0.75 * bone + self.radius[f"{finger}3"] * palmar / np.linalg.norm(palmar)
            chain[finger] = points
        return chain, pads

    def gap(self, rots):
        """Millimetres between the skins of the thumb tip and the middle fingertip (negative: overlap)."""
        c = self.place(rots)[0]
        return segment_distance(c["thumb"][2], c["thumb"][3], c["middle"][2], c["middle"][3]) - self.radius["thumb3"] - self.radius["middle3"]

    def overlaps(self, chain, touching):
        """How deep thumb and middle finger sink into their neighbours, mm per pair."""
        pairs = [(f"thumb{a}", f"index{b}") for a in (2, 3) for b in (1, 2, 3)]
        pairs += [(f"thumb{a}", f"middle{b}") for a in (2, 3) for b in (1, 2, 3) if not (touching and (a, b) == (3, 3))]
        pairs += [(f"middle{a}", f"{f}{b}") for a in (2, 3) for f in ("index", "ring") for b in (2, 3)]
        out = []
        for one, two in pairs:
            (f, a), (g, b) = (one[:-1], int(one[-1])), (two[:-1], int(two[-1]))
            distance = segment_distance(chain[f][a - 1], chain[f][a], chain[g][b - 1], chain[g][b])
            out.append(max(0.0, 0.85 * (self.radius[one] + self.radius[two]) - distance))
        return np.array(out)

    def flexion(self, role, rot):
        _, before, after, axis = self.fix.floors[role]
        return fingerfix.flexion(before, rot.apply(after), axis)

    def bend(self, role, rot, degrees):
        """The joint turned about its hinge to this flexion."""
        axis = self.fix.floors[role][3]
        return R.from_rotvec(axis * np.radians(degrees - self.flexion(role, rot))) * rot

    def limits(self, role):
        return self.fix.floors[role][0], fingerfix.ceiling(role, True)

    def solve(self, start, options, touching):
        """The key pose nearest to `start` that keeps the rules. Moves thumb, index and middle finger."""
        hinged = ["middle1", "middle2", "middle3", "thumb2", "thumb3", "index1", "index2", "index3"]
        n = len(hinged)
        now = {role: self.flexion(role, start[role]) for role in hinged}
        lo = np.array([self.limits(role)[0] for role in hinged])
        hi = np.array([self.limits(role)[1] for role in hinged])
        x0 = np.array([now[role] for role in hinged])
        _, before, after, axis = self.fix.floors["middle1"]
        spread = np.cross(axis, start["middle1"].apply(after))
        spread /= np.linalg.norm(spread)

        def pose(x):
            rots = dict(start)
            for role, angle in zip(hinged, x):
                rots[role] = self.bend(role, start[role], angle)
            rots["middle1"] = R.from_rotvec(spread * np.radians(x[n])) * rots["middle1"]
            rots["thumb1"] = R.from_rotvec(np.radians(x[n + 1 :])) * start["thumb1"]
            return rots

        wish = np.concatenate((x0, np.zeros(4)))
        sigma = np.array([10, 10, 10, 12, 12, 10, 10, 10, 5, 12, 12, 12.0])

        def loss(x):
            rots = pose(x)
            chain, pads = self.place(rots)
            parts = [np.sqrt(options.pose) * (x - wish) / sigma, [np.sqrt(options.coupling) * (x[2] - DIP_PER_PIP * x[1]) / 25]]
            parts.append(np.sqrt(options.collision) * self.overlaps(chain, touching))
            if touching:
                parts.append(np.sqrt(options.contact) * (pads["thumb"] - pads["middle"]) / 2)
                skin = segment_distance(chain["thumb"][2], chain["thumb"][3], chain["middle"][2], chain["middle"][3])
                parts.append([np.sqrt(options.contact) * 2 * (skin - self.radius["thumb3"] - self.radius["middle3"] + 1)])  # pressed 1 mm
            return np.concatenate(parts)

        low = np.concatenate((lo, [-15], [-30] * 3))
        high = np.concatenate((hi, [15], [30] * 3))
        found = least_squares(loss, np.clip(wish, low + 1e-6, high - 1e-6), bounds=(low, high), x_scale=sigma, max_nfev=200)
        return pose(found.x)


def raw_bend(points, first, last):
    """Median flexion (knuckle, middle, tip joint) of the tracked middle finger over some frames."""
    p = points[first : last + 1]
    p = p[np.isfinite(p).all(axis=(1, 2))]
    if not len(p):
        return None
    bones = [p[:, b] - p[:, a] for a, b in ((0, 9), (9, 10), (10, 11), (11, 12))]
    bones = [b / np.linalg.norm(b, axis=1, keepdims=True) for b in bones]
    return [float(np.median(np.degrees(np.arccos(np.clip((a * b).sum(1), -1, 1))))) for a, b in zip(bones, bones[1:])]


def refine(glb, mapping, side, snap, points, source_times, options=None):
    """(GLB bytes with the snap rebuilt, report). `snap` holds indices into points/source_times,
    whose first entry is the start of the exported clip."""
    options = options or Options()
    doc, blob = rigmod.unpack(glb)
    blob = bytearray(blob)
    hand = Hand(doc, blob, mapping, side)
    animation = doc["animations"][-1]
    tracks, times = {}, None
    for channel in animation["channels"]:
        role = next((x for x in ROLES if mapping[x] == channel["target"]["node"]), None)
        if role and channel["target"]["path"] == "rotation":
            sampler = animation["samplers"][channel["sampler"]]
            tracks[role] = accessor(doc, blob, sampler["output"])
            times = accessor(doc, blob, sampler["input"])[:, 0].astype(float)
    if lost := [role for role in ROLES if role not in tracks]:
        raise ValueError("The export does not animate: " + ", ".join(lost))
    old = {role: R.from_quat(values.astype(float)) for role, values in tracks.items()}
    clock = np.asarray(source_times, float) - source_times[0]
    fps = 1 / np.median(np.diff(times))

    land_at = int(round(clock[snap.land] * fps))
    release_at = land_at - max(1, options.snap_frames)
    t_land, t_release = times[land_at], times[release_at]
    t_contact = max(clock[snap.contact], t_release - options.hold)
    t_contact = min(t_contact, t_release - 0.1)
    t_settle = min(t_land + 0.3, times[-1])
    fade = 0.15

    def average(t0, t1):
        inside = np.flatnonzero((times >= t0 - 1e-6) & (times <= t1 + 1e-6))
        if not len(inside):
            inside = [int(np.argmin(np.abs(times - t0)))]
        return {role: old[role][inside].mean() for role in ROLES}

    def tracked_middle(pose, t0, t1):
        """The export may pin the knuckle to its limit; the landmarks still show how far it bends."""
        first, last = np.searchsorted(clock, [t0, t1])
        bend = raw_bend(points, int(first), int(last))
        for k, degrees in enumerate(bend or [], 1):
            lo, hi = hand.limits(f"middle{k}")
            pose[f"middle{k}"] = hand.bend(f"middle{k}", pose[f"middle{k}"], np.clip(degrees, lo, hi))
        return pose

    blur = clock[snap.release] - 0.03

    def staged(pose):
        if options.perform:
            for k, degrees in enumerate(options.index_open, 1):
                pose[f"index{k}"] = hand.bend(f"index{k}", pose[f"index{k}"], degrees)
            for finger in ("ring", "pinky"):
                for k, degrees in enumerate(options.tucked, 1):
                    pose[f"{finger}{k}"] = hand.bend(f"{finger}{k}", pose[f"{finger}{k}"], degrees)
        return pose

    contact = hand.solve(staged(tracked_middle(average(t_contact, t_contact + 0.15), t_contact, t_contact + 0.15)), options, True)
    # The middle finger pushes out along the thumb just before it slips; tracking shows the start of it.
    ready = staged(tracked_middle(average(blur - 0.1, blur), blur - 0.1, blur))
    if options.perform:
        ready.update({role: contact[role] for role in ("thumb1", "thumb2", "thumb3")})
        ready.update({f"middle{k}": hand.bend(f"middle{k}", contact[f"middle{k}"], v) for k, v in enumerate(options.reach, 1)})
    load = hand.solve(ready, options, True)
    # Turning straight from one touching pose to another does not keep the touch: solve stops on the way.
    press = [contact, *(hand.solve({role: mix(contact[role], load[role], w) for role in ROLES}, options, True) for w in np.arange(1, 8) / 8), load]
    land = hand.solve(staged(average(t_land + 0.08, t_land + 0.2)), options, False)
    settle = hand.solve(staged(average(t_settle - 0.06, t_settle + 0.04)), options, False)

    new = {role: values.as_quat() for role, values in old.items()}
    changed = np.flatnonzero((times > t_contact - fade) & ((times < t_settle + fade) | options.perform))
    span = t_land - t_release
    for i in changed:
        t = times[i]
        since = t - t_land
        spring = np.exp(-since / 0.06) * np.sin(2 * np.pi * 5 * since) * 1.6 if since > 0 else 0.0
        for role in ROLES:
            finger = role[:-1]
            if t <= t_contact:
                rot = mix(old[role][i], contact[role], smoothstep((t - t_contact + fade) / fade))
            elif t <= t_release:
                w = (t - t_contact) / (t_release - t_contact)
                w = float(w**3 if options.perform else smoothstep(w)) * (len(press) - 1)  # pressure builds up
                k = min(int(w), len(press) - 2)
                rot = mix(press[k][role], press[k + 1][role], w - k)
            elif finger in ("middle", "thumb") and t < t_land - 1e-6:
                w = (t - t_release) / span
                rot = mix(load[role], land[role], w * w if finger == "middle" else w)  # friction lets go, then it flies
            elif finger not in ("middle", "thumb") and t < t_land + 0.06:
                rot = mix(load[role], land[role], smoothstep((t - t_release) / (span + 0.06)))  # dragged along, a little late
            elif t <= t_settle or options.perform:  # performed: hold the end pose
                rot = mix(land[role], settle[role], smoothstep(since / (t_settle - t_land)))
            else:
                rot = mix(settle[role], old[role][i], smoothstep((t - t_settle) / fade))
            if role in hand.fix.floors and finger == "middle" and spring:
                share = fingerfix.SHARE[int(role[-1])]
                lo, hi = hand.limits(role)
                rot = hand.bend(role, rot, np.clip(hand.flexion(role, rot) - options.rebound * spring * share, lo, hi))
            new[role][i] = rot.as_quat()
    # Between the poses the middle finger would cut through the thumb: push them apart.
    for i in range(release_at + 1, land_at):
        clear = hand.solve({role: R.from_quat(new[role][i]) for role in ROLES}, options, False)
        for role in ROLES:
            new[role][i] = clear[role].as_quat()
    for role, q in new.items():
        for i in range(1, len(q)):
            if q[i] @ q[i - 1] < 0:
                q[i] = -q[i]
        tracks[role][:] = q
    if options.perform:
        stage_arm(doc, blob, mapping, side, animation, times, t_contact, t_release, t_land, options)
    done = {role: R.from_quat(q) for role, q in new.items()}
    report = {
        "seconds": {k: round(float(v), 4) for k, v in (("contact", t_contact), ("release", t_release), ("land", t_land), ("settle", t_settle))},
        "samples": {"first": int(changed[0]), "contact": int(round(t_contact * fps)), "release": release_at, "land": land_at, "settle": int(round(t_settle * fps)), "last": int(changed[-1])},
        "fps": round(float(fps), 3),
        "before": measure(hand, old, times, t_contact, release_at, land_at),
        "after": measure(hand, done, times, t_contact, release_at, land_at),
    }
    return rigmod.pack(doc, bytes(blob)), report


def stage_arm(doc, blob, mapping, side, animation, times, t_contact, t_release, t_land, options):
    """Hold the arm near its pose at the release, then let the wrist load and flick."""
    fingers = {mapping[role] for role in ROLES}
    ramp = smoothstep((times - t_contact + 0.25) / 0.35) * max(options.steady, 1e-6)
    at = int(np.argmin(np.abs(times - t_release)))
    r = rigmod.Rig(doc)
    for channel in animation["channels"]:
        node, path = channel["target"]["node"], channel["target"]["path"]
        if node in fingers or not on_arm(r, node, mapping["wrist"]):
            continue
        track = accessor(doc, blob, animation["samplers"][channel["sampler"]]["output"])
        if path != "rotation":
            track[:] = track + (track[at] - track) * ramp[:, None]
            continue
        rots = R.from_quat(track.astype(float))
        held = R.concatenate([mix(q, rots[at], w) for q, w in zip(rots, ramp)])
        if node == r.parents.get(mapping["wrist"]):
            bone = r.local[mapping["wrist"]][:3, 3]
            held = held * R.from_rotvec(np.outer(np.radians(options.turn) * ramp / max(options.steady, 1e-6), bone / np.linalg.norm(bone)))
        if node == mapping["wrist"]:
            # The wrist hinge runs across the palm; the fingers' own hinge gives its sign.
            across = np.linalg.inv(rigmod.orientation(r.world[node])) @ (r.world[mapping["index1"]][:3, 3] - r.world[mapping["pinky1"]][:3, 3])
            across = across / np.linalg.norm(across)
            along = np.linalg.inv(rigmod.orientation(r.world[node])) @ (r.world[mapping["middle1"]][:3, 3] - r.world[node][:3, 3])
            fix = fingerfix.FingerFix(r, mapping, side, {f: 1.0 for f in fingerfix.FINGERS})
            _, before, _, axis = fix.floors["middle1"]
            parent = rigmod.orientation(r.world[r.parents[mapping["middle1"]]])
            closing = np.linalg.inv(rigmod.orientation(r.world[node])) @ parent @ np.cross(axis, before)
            if np.cross(across, along) @ closing < 0:
                across = -across
            back = np.where(times <= t_release, smoothstep((times - t_release + 0.28) / 0.28), 0) * options.wind_up
            since = times - t_release
            whip = np.where(since > 0, np.exp(-np.maximum(since - 0.06, 0) / 0.16) * np.minimum(since / 0.05, 1), 0) * options.flick
            loosen = np.where(since > 0, options.wind_up * np.maximum(1 - since / 0.05, 0), 0)
            held = held * R.from_rotvec(np.outer(np.radians(whip - back - loosen), across))
        q = held.as_quat()
        for i in range(1, len(q)):
            if q[i] @ q[i - 1] < 0:
                q[i] = -q[i]
        track[:] = q


def on_arm(r, node, wrist):
    """The wrist, a bone above it, or a helper (twist) bone hanging off those."""
    above = {wrist}
    top = wrist
    while (top := r.parents.get(top)) is not None:
        above.add(top)
    return node in above or r.parents.get(node) in above - {wrist}


def measure(hand, rots, times, t_contact, release, land):
    """Numbers to compare the motion before and after the rebuild."""
    hold = np.flatnonzero((times >= t_contact) & (times <= times[release] + 1e-6))
    at = lambda i: {role: rots[role][i] for role in ROLES}
    gaps = [hand.gap(at(i)) for i in hold]
    total = np.array([sum(hand.flexion(f"middle{k}", rots[f"middle{k}"][i]) for k in (1, 2, 3)) for i in range(len(times))])
    around = slice(max(release - 6, 0), min(land + 10, len(times)))
    fps = 1 / np.median(np.diff(times))
    window = [i for i in range(max(hold[0] - 9, 0), min(land + 27, len(times)))]
    over = 0
    for i in window:
        for role in hand.fix.floors:
            lo, hi = hand.limits(role)
            angle = hand.flexion(role, rots[role][i])
            over += angle < lo - 0.5 or angle > hi + 0.5
    jitter = [np.degrees((rots[r][hold[2:]] * rots[r][hold[1:-1]].inv() * rots[r][hold[1:-1]].inv() * rots[r][hold[:-2]]).magnitude()).mean() for r in ("middle1", "middle2", "middle3", "thumb1", "thumb2")]
    return {
        "contact_gap_mm": {"mean": round(float(np.mean(gaps)), 1), "worst": round(float(max(gaps, key=abs)), 1)},
        "overlap_mm": round(float(max(hand.overlaps(hand.place(at(i))[0], i <= release).max() for i in window)), 1),
        "snap_travel_deg": round(float(total[land] - total[release]), 1),
        "peak_speed_deg_s": round(float(np.abs(np.diff(total[around])).max() * fps)),
        "over_limit": int(over),
        "hold_jitter_deg": round(float(np.mean(jitter)), 2),
    }
