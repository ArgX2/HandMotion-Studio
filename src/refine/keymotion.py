"""A motion stored as its key poses: made from an export, edited in small steps, checked and played.

The JSON form is the source of truth. It names every key with its time, what each finger does and the
Bezier timing to the next key, so a person or any AI can say "key 5: straighten the index" and have
the whole motion rebuilt from it.
"""

import numpy as np
from scipy.spatial.transform import Rotation as R

from src.arm import fingerfix
from src.core import rig as rigmod
from src.refine import accents, keyposes, springs, tension
from src.refine import flow as flowing
from src.refine.keyposes import Track
from src.refine.snap_refine import ROLES, Hand, accessor

FINGERS = fingerfix.FINGERS
EASES = {"soft": (0.42, 0.0, 0.58, 1.0), "linear": (1 / 3, 1 / 3, 2 / 3, 2 / 3), "accelerate": (0.6, 0.0, 0.9, 0.7), "arrive": (0.1, 0.4, 0.3, 1.0), "snap": (0.85, 0.0, 0.95, 0.4)}
DEEP = 4.0  # mm of finger overlap worth reporting


def tidy(values, digits=6):
    return [round(float(v), digits) for v in values]


class KeyMotion:
    def __init__(self, glb, mapping, side):
        self.source, self.mapping, self.side = glb, {k: int(v) for k, v in mapping.items()}, side
        doc, blob = rigmod.unpack(glb)
        self.names = [n.get("name", str(i)) for i, n in enumerate(doc["nodes"])]
        self.hand = Hand(doc, blob, self.mapping, side)
        self.role = {self.mapping[r]: r for r in ROLES}
        self.elastic = 1.0  # 0: exactly the curves, 1: natural, 2: exaggerated
        self.snap = 1.0  # the same for the wrist: counter-move, overshoot, settling
        self.flow = 1.0  # how much of the filmed small movement lies on the keys
        self.tension = 1.0  # how much muscles and tendons tie the joints together
        self.rig = rigmod.Rig(doc)
        self.tracks = {}
        wrist = self.mapping["wrist"]
        # Twist bones beside the wrist share its turn about the forearm, so they are keyed with it.
        beside = {wrist, *next((n["children"] for n in doc["nodes"] if wrist in n.get("children", ())), ())}
        animation = doc["animations"][-1]
        for channel in animation["channels"]:
            node, path = channel["target"]["node"], channel["target"]["path"]
            sampler = animation["samplers"][channel["sampler"]]
            view = np.array(accessor(doc, blob, sampler["output"]), float)
            self.times = accessor(doc, blob, sampler["input"])[:, 0].astype(float)
            name = "fingers" if node in self.role else "wrist" if node in beside and path == "rotation" else "arm"
            track = self.tracks.setdefault(name, Track(name, [], [], 0.0))
            track.nodes.append((node, path))
            track.parts.append(self.role[node][:-1] if name == "fingers" else "arm")
            track.values.append(keyposes.aligned(view) if path == "rotation" else view)
        if "fingers" not in self.tracks or len(self.tracks["fingers"].nodes) != len(ROLES):
            raise ValueError("The export must animate every finger joint of one hand")
        self.fps = 1 / float(np.median(np.diff(self.times)))
        self.count = len(self.times)

    # -- making and storing --------------------------------------------------

    def extract(self, options=None):
        options = options or keyposes.Options()
        for name, track in self.tracks.items():
            track.tolerance = {"fingers": options.tolerance, "wrist": options.wrist_tolerance}.get(name, options.arm_tolerance)
            wanted = {f for s in self.snaps() for f in (s.start, s.end)} if name == "wrist" else ()
            keyposes.solve(track, self.fps, options, wanted=wanted)
        return self

    def filmed_wrist(self):
        t = self.tracks.get("wrist")
        at = t and next((i for i, n in enumerate(t.nodes) if n == (self.mapping["wrist"], "rotation")), None)
        return None if at is None else t.values[at]

    def snaps(self):
        """The filmed snaps of the wrist, whatever the keys have become."""
        if not hasattr(self, "found"):
            q = self.filmed_wrist()
            self.found = [] if q is None else accents.find(q, self.fps)
        return self.found

    def wrist_frame(self):
        """Rows: the bending, sideways and lengthwise axis of the hand in the wrist bone."""
        turn, long, _ = self.hand.base["middle"]
        bend = turn.apply(self.hand.fix.floors["middle1"][3])
        long = np.asarray(long, float) - bend * (bend @ long)
        if np.linalg.norm(long) < 1e-6:  # no palm in this rig: any axis across the bend
            long = np.cross(bend, np.eye(3)[np.abs(bend).argmin()])
        long /= np.linalg.norm(long)
        return np.array([bend, np.cross(long, bend), long])

    def to_json(self):
        return {
            "version": 1, "elastic": self.elastic, "snap": self.snap, "flow": self.flow, "tension": self.tension, "side": self.side, "mapping": self.mapping, "fps": round(self.fps, 4), "samples": self.count,
            "tracks": {
                name: {
                    "bones": [[self.names[node], path] for node, path in t.nodes],
                    "keys": [
                        {"key": k, "sample": int(t.keys[k]), "seconds": round(float(self.times[t.keys[k]]), 3), **(self.describe(k) if name == "fingers" else {}),
                         "to_next": None if k == len(t.keys) - 1 else "hold" if t.curves[k] is None else {p: tidy(c, 4) for p, c in t.curves[k].items()} if isinstance(t.curves[k], dict) else tidy(t.curves[k], 4),
                         "pose": [tidy(v) for v in t.poses[k]]}
                        for k in range(len(t.keys))
                    ],
                }
                for name, t in self.tracks.items()
            },
        }

    def load(self, data):
        if data["samples"] != self.count or data["mapping"] != self.mapping:
            raise ValueError("These key poses belong to another motion")
        self.elastic = float(data.get("elastic", 1.0))
        self.snap = float(data.get("snap", 1.0 if "wrist" in data["tracks"] else 0.0))
        self.flow = float(data.get("flow", 0.0))
        self.tension = float(data.get("tension", 0.0))
        for name, t in self.tracks.items():
            stored = data["tracks"].get(name) or data["tracks"]["arm"]  # older files key the wrist with the arm
            bones = [tuple(b) for b in stored["bones"]]
            at = [bones.index((self.names[node], path)) for node, path in t.nodes]
            keys = stored["keys"]
            t.keys = [k["sample"] for k in keys]
            t.poses = [[np.array(k["pose"][i], float) for i in at] for k in keys]
            t.curves = [None if k["to_next"] == "hold" else {p: tuple(c) for p, c in k["to_next"].items()} if isinstance(k["to_next"], dict) else tuple(k["to_next"]) for k in keys[:-1]]
        return self

    # -- reading -------------------------------------------------------------

    def bends(self, pose):
        """finger -> flexion of its joints in degrees (the thumb has two)."""
        rots = {self.role[node]: R.from_quat(q) for (node, _), q in zip(self.tracks["fingers"].nodes, pose)}
        return {f: [round(self.hand.flexion(f"{f}{k}", rots[f"{f}{k}"])) for k in (1, 2, 3) if f"{f}{k}" in self.hand.fix.floors] for f in FINGERS}

    def describe(self, k):
        bends = self.bends(self.tracks["fingers"].poses[k])
        closed = {f: round(100 * sum(max(v, 0) for v in b) / sum(fingerfix.CLOSED["thumb" if f == "thumb" else "finger"].values())) for f, b in bends.items()}
        # Tracking reads a straight finger as up to 45 percent closed, so "straight" is generous.
        state = {f: "straight" if c < (25 if f == "thumb" else 48) else "closed" if c > 70 else "half" for f, c in closed.items()}
        straight = [f for f in FINGERS if state[f] == "straight"]
        four = [state[f] for f in FINGERS[1:]]
        label = "open hand" if len(straight) == 5 else "fist" if four == ["closed"] * 4 else "+".join(straight) + " out" if straight else "loose hand"
        return {"label": label, "closed_percent": closed, "bend_deg": bends}

    def table(self):
        lines = [f"elastic {self.elastic:g}, snap {self.snap:g}, flow {self.flow:g}, tension {self.tension:g}"]
        for name, t in self.tracks.items():
            lines.append(f"{name}: {len(t.keys)} keys (of {self.count} frames)")
            for k in range(len(t.keys)):
                then = "" if k == len(t.keys) - 1 else " -> hold" if t.curves[k] is None else " -> own timing per finger" if isinstance(t.curves[k], dict) else " -> bezier " + ",".join(f"{v:.2f}" for v in t.curves[k])
                about = ""
                if name == "fingers":
                    d = self.describe(k)
                    about = f"  {d['label']:<22} closed% " + " ".join(f"{f} {c}" for f, c in d["closed_percent"].items())
                lines.append(f"  key {k:>2}  {self.times[t.keys[k]]:.3f}s frame {t.keys[k]}{about}{then}")
        return "\n".join(lines)

    # -- editing -------------------------------------------------------------

    def edit(self, changes):
        """Apply changes in order; nothing is kept when one of them is wrong."""
        kept = {n: (list(t.keys), [list(p) for p in t.poses], list(t.curves)) for n, t in self.tracks.items()}
        feel = self.elastic, self.snap, self.flow, self.tension
        try:
            for change in changes:
                self.apply(change)
        except (KeyError, TypeError, ValueError, IndexError) as e:
            self.elastic, self.snap, self.flow, self.tension = feel
            for n, t in self.tracks.items():
                t.keys, t.poses, t.curves = kept[n]
            raise ValueError(f"{change}: {e!r}" if isinstance(e, (KeyError, TypeError, IndexError)) else f"{change}: {e}") from None

    def apply(self, change):
        t = self.tracks[change.get("track", "fingers")]
        op = change["op"]
        last = len(t.keys) - 1
        if op == "feel":
            given = {k: float(change[k]) for k in ("elastic", "snap", "flow", "tension") if k in change}
            if not given or not all(0 <= v <= 2 for v in given.values()):
                raise ValueError("feel takes elastic, snap, flow and/or tension, each 0..2")
            for name, value in given.items():
                setattr(self, name, value)
            return
        if op == "ease" and change["key"] == "all":
            for k, now in enumerate(t.curves):
                if now is not None:
                    self.apply({**change, "key": k})
            return
        k = None
        if op != "add":
            k = int(change["key"])
            if not 0 <= k <= last:
                raise ValueError(f"there are keys 0..{last}")
        if op == "bend":
            if t.name != "fingers" or change["finger"] not in FINGERS:
                raise ValueError("bend takes a finger: " + ", ".join(FINGERS))
            self.bend(t, k, change)
        elif op == "track":
            finger = change.get("finger")
            if finger is not None and (t.name != "fingers" or finger not in FINGERS):
                raise ValueError("finger is one of " + ", ".join(FINGERS))
            pose = keyposes.average(t.values, max(t.keys[k] - 1, 0), min(t.keys[k] + 1, self.count - 1))
            for i, part in enumerate(t.parts):
                if finger in (None, part):
                    for j in self.together(t, k):
                        t.poses[j][i] = pose[i] if len(pose[i]) != 4 or pose[i] @ t.poses[j][i] >= 0 else -pose[i]
        elif op == "turn":
            turn = R.from_euler("xyz", [float(v) for v in change["degrees"]], degrees=True)
            at = next((i for i, (node, path) in enumerate(t.nodes) if path == "rotation" and change["bone"] in (self.names[node], self.role.get(node))), None)
            if at is None:
                raise ValueError("no such bone in this track; the bones are " + ", ".join(self.role.get(n, self.names[n]) for n, _ in t.nodes))
            for j in self.together(t, k):
                t.poses[j][at] = (R.from_quat(t.poses[j][at]) * turn).as_quat()
        elif op == "copy":
            source = [v.copy() for v in t.poses[int(change["from"])]]
            if int(change["from"]) < 0:
                raise ValueError("no such key")
            for j in self.together(t, k):
                t.poses[j] = [v.copy() for v in source]
        elif op == "move":
            sample = round(float(change["seconds"]) * self.fps)
            if k in (0, last) or not t.keys[k - 1] < sample < t.keys[k + 1]:
                raise ValueError("a key moves only between its neighbours; the first and last stay")
            t.keys[k] = sample
        elif op == "ease":
            curve = change["curve"]
            if k == last:
                raise ValueError("the last key has nothing after it")
            if curve == "hold":
                t.curves[k], t.poses[k + 1] = None, [v.copy() for v in t.poses[k]]
                return
            if curve == "filmed":
                t.curves[k] = keyposes.filmed(t, t.keys[k], t.keys[k + 1], keyposes.Options.ease)
                return
            curve = EASES[curve] if isinstance(curve, str) else tuple(float(v) for v in curve)
            if len(curve) != 4 or not (0 <= curve[0] <= 1 and 0 <= curve[2] <= 1 and np.isfinite(curve).all()):
                raise ValueError("curve is [x1, y1, x2, y2] with x in 0..1, or " + ", ".join(["filmed", *EASES, "hold"]))
            t.curves[k] = curve
        elif op == "delete":
            if k in (0, last):
                raise ValueError("the first and last key stay")
            both = t.curves[k - 1] is None and t.curves[k] is None
            del t.keys[k], t.poses[k], t.curves[k]
            t.curves[k - 1] = None if both else EASES["soft"]
        elif op == "add":
            sample = round(float(change["seconds"]) * self.fps)
            if not 0 < sample < self.count - 1 or sample in t.keys:
                raise ValueError("there is a key already, or the time is outside the motion")
            now = [v[sample].copy() for v in keyposes.play(t, self.count)]
            k = int(np.searchsorted(t.keys, sample))
            hold = t.curves[k - 1] is None
            t.keys.insert(k, sample)
            t.poses.insert(k, now)
            t.curves[k - 1 : k] = [None, None] if hold else [EASES["soft"], EASES["soft"]]
        else:
            raise ValueError("op is one of bend, track, turn, copy, move, ease, delete, add, feel")

    def together(self, t, k):
        """A key and the ones it is held with: they stay one pose."""
        first = last = k
        while first > 0 and t.curves[first - 1] is None:
            first -= 1
        while last < len(t.curves) and t.curves[last] is None:
            last += 1
        return range(first, last + 1)

    def bend(self, t, k, change):
        finger = change["finger"]
        joints = [j for j in (1, 2, 3) if f"{finger}{j}" in self.hand.fix.floors]
        if "percent" in change:
            share = fingerfix.CLOSED["thumb" if finger == "thumb" else "finger"]
            wanted = [float(change["percent"]) / 100 * share[j] for j in joints]
        else:
            wanted = [float(v) for v in change["degrees"]]
        if len(wanted) != len(joints) or not np.isfinite(wanted).all():
            raise ValueError(f"degrees takes {len(joints)} numbers for this finger")
        for j, degrees in zip(joints, wanted):
            role = f"{finger}{j}"
            low, high = self.hand.limits(role)
            at = next(i for i, (node, _) in enumerate(t.nodes) if self.role[node] == role)
            for key in self.together(t, k):
                t.poses[key][at] = self.hand.bend(role, R.from_quat(t.poses[key][at]), float(np.clip(degrees, low, high))).as_quat()

    # -- playing and checking --------------------------------------------------

    def play(self, elastic=None, snap=None, flow=None, tense=None):
        """{(node, path): values of every sample}. Without arguments as the motion is set; elastic=0
        alone gives the bare curves."""
        snap = (0.0 if elastic == 0 else self.snap) if snap is None else snap
        amount = (0.0 if elastic == 0 else self.flow) if flow is None else flow
        tense = (0.0 if elastic == 0 else self.tension) if tense is None else tense
        elastic = self.elastic if elastic is None else elastic
        out = {}
        for t in self.tracks.values():
            values = keyposes.play(t, self.count)
            if amount > 0 and t.name == "fingers":
                tips = [self.role[n][-1] == "3" and self.role[n] != "thumb3" for n, _ in t.nodes]
                values = [flowing.trail(q, t.keys, self.fps, amount) if tip else q for q, tip in zip(values, tips)]
            out.update(zip(t.nodes, flowing.add(values, self.leftover(t), amount) if amount > 0 else values))
        wrist = self.mapping["wrist"], "rotation"
        if snap > 0 and wrist in out:
            q = accents.prepare(out[wrist], self.kept_snaps(), self.fps, snap)
            out[wrist] = springs.wrist(q, self.wrist_frame(), self.fps, snap)
        tone = self.tense(out, tense) if tense > 0 else {}
        if elastic <= 0:
            return out
        arm = self.tracks.get("arm")
        if arm:
            out.update(zip(arm.nodes, springs.apply([out[n] for n in arm.nodes], arm.parts, [0] * len(arm.nodes), self.fps, elastic)))
        t = self.tracks["fingers"]
        values = [out[n] for n in t.nodes]
        alpha = springs.swing(self.hand_turns(out), self.fps)
        push, joints = [], []
        for (node, _), q in zip(t.nodes, values):
            role = self.role[node]
            joints.append(int(role[-1]))
            hinge = self.hand.fix.floors.get(role)
            if hinge is None or role[-1] != "1":
                push.append(None)
                continue
            axis = hinge[3]  # in the parent bone; the bone between it and the wrist does not move
            felt = springs.DRAG * (alpha @ self.hand.base[role[:-1]][0].apply(axis))
            # d/dt of a turn about `axis` (parent side), as quaternion components
            push.append(0.5 * (R.from_quat(np.append(axis, 0.0)) * R.from_quat(q)).as_quat() * felt[:, None])
        moved = springs.apply(values, t.parts, joints, self.fps, elastic, push, {f: tense * tension.STIFFER * v for f, v in tone.items()}, {f: tense * tension.CALMER * v for f, v in tone.items()})
        for (node, path), q in zip(t.nodes, moved):
            hinge = self.hand.fix.floors.get(self.role[node])
            if hinge is not None:
                q = springs.within(q, *hinge[1:], *self.hand.limits(self.role[node]))
            out[node, path] = q
        if tense > 0:  # a finger pressed on the thumb and its blow are aimed: no tension there
            loose = self.play(elastic, snap, amount, 0.0)
            turns = {self.role[n[0]]: loose[n] for n in t.nodes}
            gap, back = np.full(self.count, 99.0), round(tension.TOUCH_SECONDS * self.fps) + 1
            for a, b in zip(t.keys, t.keys[1:]):
                if (b - a) / self.fps < tension.STRIKE:  # measuring takes time, so only where it matters
                    for i in range(max(a - back, 0), a):
                        gap[i] = self.hand.gap({r: R.from_quat(q[i]) for r, q in turns.items()})
            share = tension.share(t.keys, gap, self.fps)[:, None]
            for n in t.nodes:
                if self.role[n[0]][:-1] in ("thumb", "middle"):
                    a, b = loose[n], out[n]
                    mixed = a + share * (np.where((a * b).sum(1, keepdims=True) < 0, -b, b) - a)
                    out[n] = mixed / np.linalg.norm(mixed, axis=1, keepdims=True)
        return out

    def tense(self, out, amount):
        """Lay the pull of muscles and tendons on the played values; returns the effort per finger."""
        t = self.tracks["fingers"]
        hinges = {self.role[n[0]]: (n, self.hand.fix.floors[self.role[n[0]]]) for n in t.nodes if self.role[n[0]] in self.hand.fix.floors}
        bends = {role: springs.bends(R.from_quat(out[n]), *hinge[1:]) for role, (n, hinge) in hinges.items()}
        wrist = self.mapping["wrist"], "rotation"
        frame, bent = self.wrist_frame(), np.zeros(self.count)
        if wrist in out:
            turns = R.from_quat(out[wrist])
            bent = (turns[0].inv() * turns).as_rotvec(degrees=True) @ frame[0]
        pull, cock = tension.pull(bends, bent, self.fps, amount)
        for role, (n, hinge) in hinges.items():
            out[n] = tension.turn(out[n], hinge[3], pull[role])
        if wrist in out:
            new = (R.from_quat(out[wrist]) * R.from_rotvec(np.outer(cock, frame[0]), degrees=True)).as_quat()
            out[wrist] = np.where((new * out[wrist]).sum(1, keepdims=True) < 0, -new, new)
        return tension.effort(bends, self.fps)

    def leftover(self, t):
        """flow.leftover, kept until the keys move (playing is asked for often)."""
        known = tuple(t.keys), tuple(c is None for c in t.curves)
        store = self.__dict__.setdefault("left", {})
        if store.get(t.name, (None,))[0] != known:
            store[t.name] = known, flowing.leftover(t, self.fps)
        return store[t.name][1]

    def kept_snaps(self):
        """Snaps the wrist keys still make: one that was edited away gets no counter-move."""
        keys = self.tracks["wrist"].keys
        return [s for s in self.snaps() if s.start in keys]

    def hand_turns(self, played):
        """World rotation of the wrist bone at every sample."""
        turn = R.from_quat(np.tile([0.0, 0, 0, 1], (self.count, 1)))
        for node in self.rig.chain(self.mapping["wrist"]):
            q = played.get((node, "rotation"))
            turn = turn * (R.from_quat(q) if q is not None else R.from_matrix(rigmod.orientation(self.rig.local[node])))
        return turn

    def glb(self, elastic=None):
        doc, blob = rigmod.unpack(self.source)
        blob = bytearray(blob)
        played = self.play(elastic)
        animation = doc["animations"][-1]
        for channel in animation["channels"]:
            target = channel["target"]["node"], channel["target"]["path"]
            accessor(doc, blob, animation["samplers"][channel["sampler"]]["output"])[:] = played[target]
        return rigmod.pack(doc, bytes(blob))

    def check(self):
        """What a look at still pictures may miss, tied to keys: limits, fingers through fingers, distance to the tracking."""
        t = self.tracks["fingers"]
        played = self.play()
        new = [played[n] for n in t.nodes]
        roles = [self.role[node] for node, _ in t.nodes]
        problems = []
        for k in range(len(t.keys)):
            for role, q in zip(roles, t.poses[k]):
                if role in self.hand.fix.floors:
                    low, high = self.hand.limits(role)
                    angle = self.hand.flexion(role, R.from_quat(q))
                    if not low - 1 <= angle <= high + 1:
                        problems.append(f"key {k}: {role} bends {angle:.0f} deg (allowed {low:.0f}..{high:.0f})")
        turns = {role: R.from_quat(v) for role, v in zip(roles, new)}
        deep = np.array([self.hand.overlaps(self.hand.place({r: q[i] for r, q in turns.items()})[0], False).max() for i in range(self.count)])
        for k in range(len(t.keys) - 1):
            part = deep[t.keys[k] : t.keys[k + 1] + 1]
            if part.max() > DEEP:
                problems.append(f"key {k}..{k + 1}: fingers overlap up to {part.max():.0f} mm at frame {t.keys[k] + int(part.argmax())}")
        off = {}
        for name, track in self.tracks.items():
            now = [played[n] for n in track.nodes]
            d = [2 * np.degrees(np.arccos(np.clip(np.abs((a * b).sum(1)), 0, 1))) for a, b in zip(track.values, now) if a.shape[1] == 4]
            off[name] = {"mean": round(float(np.mean(d)), 2), "p95": round(float(np.percentile(d, 95)), 2)}
        q = self.filmed_wrist()
        snaps = [] if q is None else accents.compare(q, played[self.mapping["wrist"], "rotation"], self.snaps(), self.fps)
        return {"problems": problems, "difference_from_tracking_deg": off, "wrist_snaps": snaps}
