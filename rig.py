import json
import re
import struct

import numpy as np
from scipy.spatial.transform import Rotation as R

FINGERS = ["thumb", "index", "middle", "ring", "pinky"]
ROLES = ["wrist"] + [f + str(i) for f in FINGERS for i in range(1, 4)]
# Shoulder-to-forearm chain. These are never animated; they only describe the rig and
# the wrist position the output keeps.
ARM_ROLES = ["clavicle", "deltoid", "upperarm", "forearm"]


def pack(doc, blob=b""):
    data = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    data += b" " * (-len(data) % 4)
    blob += b"\0" * (-len(blob) % 4)
    chunks = struct.pack("<I4s", len(data), b"JSON") + data
    if blob:
        chunks += struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, len(chunks) + 12) + chunks


def unpack(data):
    if len(data) < 20 or data[:8] != b"glTF\x02\0\0\0":
        raise ValueError("Expected GLB 2")
    n = int.from_bytes(data[12:16], "little")
    doc = json.loads(data[20 : 20 + n])
    if any("uri" in a for k in ("buffers", "images") for a in doc.get(k, [])):
        raise ValueError("Embed all GLB assets")
    return doc, data[28 + n :]


BODY_WIDTH = 0.6  # x distance between the two standard hands (metres)
# Standard arm chain of the right side, world joints (x, y, z): the left side is mirrored.
ARM_JOINTS = [
    ("clavicle", (0.30, -0.55, 0.0)),
    ("deltoid", (0.14, -0.55, 0.0)),
    ("upper_arm", (0.06, -0.55, 0.0)),
    ("forearm", (0.02, -0.28, 0.0)),
]


def standard_hand(nodes, side):
    """Append one hand (wrist first) and return its root index. The left hand is mirrored."""
    sign = 1 if side == "r" else -1
    root = len(nodes)
    nodes.append(
        {
            "name": f"hand_{side}",
            "children": [],
            "translation": [0.0 if side == "r" else BODY_WIDTH, 0.0, 0.0],
        }
    )
    for finger, x in zip(FINGERS, [-0.047, -0.024, 0, 0.022, 0.042]):
        parent = root
        for i in range(1, 5):
            nodes[parent]["children"].append(len(nodes))
            parent = len(nodes)
            nodes.append(
                {
                    "name": f"{finger}_{i:02}_{side}",
                    "translation": [sign * x, 0.034 if finger == "thumb" else 0.08, 0]
                    if i == 1
                    else [0, [0, 0, 0.04, 0.027, 0.02][i], 0],
                    "children": [],
                }
            )
    return root


def standard_arm(nodes, side):
    """Append clavicle -> deltoid -> upper arm -> forearm of one side; return its root index."""
    sign = 1 if side == "R" else -1
    root = len(nodes)
    prev = (0.0, 0.0, 0.0)
    parent = None
    for name, (x, y, z) in ARM_JOINTS:
        wx = x if sign == 1 else BODY_WIDTH - x
        nodes.append(
            {
                "name": f"{name}.{side}",
                "translation": [wx - prev[0], y - prev[1], z - prev[2]],
                "children": [],
            }
        )
        if parent is not None:
            nodes[parent]["children"].append(len(nodes) - 1)
        parent = len(nodes) - 1
        prev = (wx, y, z)
    return root


def standard():
    """Both hands (right first, so its indices never change) and both arms with shoulders."""
    nodes = []
    roots = [standard_hand(nodes, "r"), standard_hand(nodes, "l")]
    roots += [standard_arm(nodes, "R"), standard_arm(nodes, "L")]
    for node in nodes:
        if not node["children"]:
            del node["children"]
    return {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": roots}],
        "nodes": nodes,
    }


# Blender/Sketchfab style: "f_index.02.R_013", "hand.L_031", "forearm.R.001_09",
# "thumb.03.R_end_056". The numeric tail is the exporter's node counter, not a bone number.
EXPORTED = re.compile(
    r"^(?P<base>.+?)\.(?P<side>[RL])(?P<dup>\.\d+)?(?P<end>_end)?(?:_\d+)?$"
)
ARM_NAMES = {
    "clavicle": "clavicle",
    "shoulder": "clavicle",
    "deltoid": "deltoid",
    "upper_arm": "upperarm",
    "upperarm": "upperarm",
    "arm": "upperarm",
    "forearm": "forearm",
    "lowerarm": "forearm",
}
BIPED = re.compile(r"^(?:Bip001|Bones) ([LR]) ([A-Za-z]+\d*)(?:_\d+)?$", re.IGNORECASE)
ARM_PART = r"(?:clavicle|shoulder|deltoid|(?:upper|lower|fore)[ _.\-]*arm|arm)"
SIDE_PART = r"(?:left|right|l|r)"
ARM_PREFIX = re.compile(rf"^({SIDE_PART})[ _.\-]*({ARM_PART})$", re.IGNORECASE)
ARM_SUFFIX = re.compile(rf"^({ARM_PART})[ _.\-]*({SIDE_PART})$", re.IGNORECASE)


def biped_role(name):
    match = BIPED.fullmatch(name.strip())
    if not match:
        return None
    side, bone = match.groups()
    side = "Left" if side.upper() == "L" else "Right"
    bone = bone.lower()
    finger = re.fullmatch(r"finger([0-4])([12])?", bone)
    if finger:
        return side, FINGERS[int(finger[1])] + str(int(finger[2] or 0) + 1)
    return side, "wrist" if bone == "hand" else ARM_NAMES.get(bone)


def exported(name):
    """Role of a side-suffixed (.R/.L) name, or None when the name is not in that style."""
    m = EXPORTED.match(name.strip())
    if not m:
        return None
    side = "Right" if m["side"] == "R" else "Left"
    base = m["base"].lower()
    if m["end"] or base.endswith("_end"):
        return side, None
    found = re.fullmatch(r"(?:f_)?(thumb|index|middle|ring|pinky)\.0?([1-3])", base)
    if found:
        return side, found[1] + found[2]
    if base == "hand":
        return side, "wrist"
    if base in ARM_NAMES:
        return side, ARM_NAMES[base]
    # Remaining known parts (palm_*, forearm twist, ...) are skipped, never guessed.
    return side, None


def arm_role(name):
    """(side, arm role) for a clavicle/deltoid/upper arm/forearm bone, else None."""
    found = biped_role(name) or exported(name)
    if found and found[1] in ARM_ROLES:
        return found
    core = re.sub(r"_\d+$", "", name.strip().rsplit(":", 1)[-1])
    if match := ARM_PREFIX.fullmatch(core):
        side, bone = match.groups()
    elif match := ARM_SUFFIX.fullmatch(core):
        bone, side = match.groups()
    else:
        return None
    role = ARM_NAMES[re.sub(r"[ _.\-]", "", bone.lower())]
    return ("Right" if side.lower().startswith("r") else "Left"), role


def names(name):
    found = biped_role(name) or exported(name)
    if found:
        return found
    tokens = re.findall(
        "[a-z]+|[0-9]+", re.sub("([a-z])([A-Z])", r"\1 \2", name).lower()
    )
    label = "".join(tokens)
    side = (
        "Left"
        if "left" in label or "l" in tokens
        else "Right"
        if "right" in label or "r" in tokens
        else None
    )
    if any(
        w in label
        for w in ("twist", "helper", "meta", "socket", "ik", "end", "tip", "aux")
    ):
        return side, None
    for f in FINGERS:
        if f in label.replace("little", "pinky"):
            nums = [int(t) for t in tokens if t.isdigit()]
            return side, f + str(nums[-1]) if nums else None
    return (
        side,
        "wrist"
        if "wrist" in label or "hand" in tokens and "finger" not in label
        else None,
    )


class Rig:
    def __init__(self, doc):
        self.nodes = nodes = doc.get("nodes", [])
        self.parents = {}
        self.info = []
        self.labels = []
        self.world = []
        self.local = []
        for i, node in enumerate(nodes):
            for child in node.get("children", []):
                if child in self.parents or not 0 <= child < len(nodes):
                    raise ValueError("Invalid hierarchy")
                self.parents[child] = i
            self.labels.append(names(node.get("name", "")))
            m = np.eye(4)
            if "matrix" in node:
                m = np.array(node["matrix"], float).reshape(4, 4).T
            else:
                m[:3, :3] = R.from_quat(
                    node.get("rotation", [0, 0, 0, 1])
                ).as_matrix() @ np.diag(node.get("scale", [1] * 3))
                m[:3, 3] = node.get("translation", [0] * 3)
            self.local.append(m)
        for i, node in enumerate(nodes):
            path = self.chain(i)
            world = np.eye(4)
            for j in path:
                world = world @ self.local[j]
            self.world.append(world)
            self.info.append(
                {
                    "id": i,
                    "name": node.get("name", str(i)),
                    "parent": self.parents.get(i),
                    "path": "/".join(nodes[j].get("name", str(j)) for j in path),
                }
            )

    def chain(self, i):
        path = [i]
        while i in self.parents:
            i = self.parents[i]
            if i in path:
                raise ValueError("Cycle in rig")
            path.append(i)
        return path[::-1]

    def candidates(self, role, side, out):
        prev = (
            "wrist"
            if role.endswith("1")
            else role[:-1] + str(int(role[-1]) - 1)
            if role != "wrist"
            else None
        )
        return [
            i
            for i, (s, r) in enumerate(self.labels)
            if r == role
            and s in (None, side)
            and (prev not in out or out[prev] in self.chain(i)[:-1])
        ]

    def ambiguous(self, side, mapping):
        """Roles with several equally plausible bones, so auto left them empty."""
        found = {}
        for role in ROLES:
            if role not in mapping:
                c = self.candidates(role, side, mapping)
                if len(c) > 1:
                    found[role] = c
        return found

    def arm(self, side):
        """Clavicle/deltoid/upper arm/forearm of one side, with every candidate bone."""
        rows = []
        for role in ARM_ROLES:
            c = [
                i
                for i, n in enumerate(self.nodes)
                if (a := arm_role(n.get("name", ""))) and a == (side, role)
            ]
            rows.append(
                {
                    "role": role,
                    "id": c[0] if len(c) == 1 else None,
                    "candidates": c,
                    "ambiguous": len(c) > 1,
                }
            )
        # Two forearms (forearm.R and forearm.R.001): the one hanging below the upper
        # arm carries the elbow; the other one is the hand branch.
        up = next((r["id"] for r in rows if r["role"] == "upperarm"), None)
        fore = rows[-1]
        fore["suggested"] = None
        if fore["id"] is None and up is not None:
            below = [i for i in fore["candidates"] if up in self.chain(i)[:-1]]
            if len(below) == 1:
                fore["suggested"] = below[0]
        return rows

    def structure(self, side, mapping):
        """How the hand chain connects to the arm chain, as plain facts for the UI."""
        wrist = mapping.get("wrist")
        arm = [r["id"] for r in self.arm(side) if r["id"] is not None]
        shared = None
        under = False
        if wrist is not None:
            up = self.chain(wrist)[:-1]
            under = any(i in up for i in arm)
            if arm and not under:
                chains = [set(self.chain(i)[:-1]) for i in arm]
                common = set(up).intersection(*chains)
                shared = max(common, key=lambda i: len(self.chain(i)), default=None)
        return {
            "hand_under_arm": under,
            "shared_parent": shared,
            "shared_parent_name": None if shared is None else self.info[shared]["name"],
            "wrist_parent": None if wrist is None else self.parents.get(wrist),
            "wrist_path": None if wrist is None else self.info[wrist]["path"],
        }

    def auto(self, side="Right", mapping=None, locked=()):
        out = {k: v for k, v in (mapping or {}).items() if k in locked}
        for role in ROLES:
            if role in locked:
                continue
            prev = (
                "wrist"
                if role.endswith("1")
                else role[:-1] + str(int(role[-1]) - 1)
                if role != "wrist"
                else None
            )
            candidates = [
                i
                for i, (s, r) in enumerate(self.labels)
                if r == role
                and s in (None, side)
                and (prev not in out or out[prev] in self.chain(i)[:-1])
            ]
            if len(candidates) == 1:
                out[role] = candidates[0]
        return out

    def errors(self, m, side, required=ROLES):
        errors = {}
        for role in set(required) | set(m) | {"wrist"}:
            i = m.get(role)
            if role not in ROLES or i is None or not 0 <= i < len(self.nodes):
                errors[role] = "Missing or invalid bone"
            elif list(m.values()).count(i) > 1:
                errors[role] = "Duplicate target"
            elif self.labels[i][0] not in (None, side):
                errors[role] = "Wrong side"
            elif role != "wrist":
                chain = self.chain(i)[:-1]
                if m.get("wrist") not in chain:
                    errors[role] = "Wrong wrist"
                for n in range(1, int(role[-1])):
                    prev = role[:-1] + str(n)
                    if prev in m and m[prev] not in chain:
                        errors[role] = "Reversed or unrelated parent"
        return errors


def unit(v):
    length = np.linalg.norm(v)
    if length < 1e-8:
        raise ValueError("Degenerate axis")
    return v / length


def basis(x, y):
    y = unit(y)
    z = unit(np.cross(x, y))
    return np.column_stack((np.cross(y, z), y, z))


def hinge(fallback, before, after):
    """Roll axis of a finger joint: the bend-plane normal, blended in as the bend grows.

    Noisy per-frame landmarks make the palm-derived roll jitter, so a bent joint
    uses its own bend plane. Straight joints keep the palm axis, which also avoids
    an undefined plane.
    """
    axis = np.cross(before, after)
    sin = np.linalg.norm(axis) / (np.linalg.norm(before) * np.linalg.norm(after))
    weight = np.clip((np.arcsin(min(sin, 1)) - 0.12) / 0.35, 0, 1)
    if weight == 0:
        return fallback
    axis = axis / np.linalg.norm(axis)
    if axis @ fallback < 0:
        axis = -axis
    mixed = (1 - weight) * fallback + weight * axis
    return mixed if np.linalg.norm(mixed) > 1e-6 else fallback


def neutral(points):
    """Open flat-hand version of a detected hand: same palm, every finger straightened.

    The rig's rest pose is a straight hand. Using it as the reference makes the output
    the absolute finger curl instead of the change from whatever pose frame 0 had.
    """
    p = np.array(points, float)
    out = p.copy()
    for j in range(5):
        base = j * 4 + 1
        # Thumb joints start at the CMC, so aim the straight thumb at its MCP.
        tip = p[base + 1] if j == 0 else p[base]
        direction = unit((tip if j == 0 else p[9]) - p[0])
        lengths = [np.linalg.norm(p[base + n + 1] - p[base + n]) for n in range(3)]
        for n in range(3):
            out[base + n + 1] = out[base + n] + direction * lengths[n]
    return out.tolist()


def frames(p):
    p = np.asarray(p) * [1, -1, -1]
    palm = basis(p[17] - p[5], p[9] - p[0])
    result = {"wrist": palm}
    for j, f in enumerate(FINGERS):
        x = palm[:, 0]
        for n in range(1, 4):
            i = j * 4 + n
            direction = p[i + 1] - p[i]
            if f == "thumb" and n == 1:
                x = np.cross(direction, palm[:, 2])
            elif f != "thumb" and n > 1:
                x = hinge(palm[:, 0], p[i] - p[i - 1], direction)
            mat = basis(x, direction)
            result[f + str(n)] = mat
            x = mat[:, 0]
    return result


def orientation(m):
    a = m[:3, :3]
    b = a / np.linalg.norm(a, axis=0)
    if not np.allclose(b.T @ b, np.eye(3), atol=1e-4) or np.linalg.det(b) < 0:
        raise ValueError("Unsupported shear or mirrored scale")
    return b


MIRROR = np.array([-1.0, 1.0, 1.0])


def mirror_points(points):
    """The same hand seen in a horizontally flipped picture (landmark x -> -x)."""
    return (np.asarray(points, float) * MIRROR).tolist()


class Solver:
    """Per-role local rotations from MediaPipe world landmarks.

    ``view`` is None for the old behaviour: the wrist output is the turn since the
    reference frame, so frame 0 always lands on the rig's rest orientation.

    With ``view`` (3x3, camera axes -> rig world: x right, y up, z toward the camera)
    the wrist output is the observed palm orientation itself, mapped into the rig by
    ``view``. It is expressed under the *rest* parent; ``armrig`` re-expresses it under
    the animated arm. Fingers are joint-relative either way and do not depend on it.
    """

    def __init__(self, rig, m, selected, reference, view=None):
        self.reference = frames(reference)
        self.transforms = {}
        self.view = None if view is None else np.asarray(view, float)
        self.palm_rest = None

        def point(role):
            return rig.world[m[role]][:3, 3]

        wrist = orientation(rig.world[m["wrist"]])
        palm = wrist
        found = False
        if all(k in m for k in ("index1", "middle1", "pinky1")):
            try:
                palm = basis(
                    point("pinky1") - point("index1"), point("middle1") - point("wrist")
                )
                found = True
            except ValueError:
                pass
        # Without the knuckle bones the rig has no palm of its own to compare with the
        # video's, so the absolute orientation is undefined: keep the relative output.
        self.absolute = self.view is not None and found
        for role in selected:
            i = m[role]
            rest = orientation(rig.local[i])
            world = orientation(rig.world[i])
            target = palm
            parent = None
            if role != "wrist":
                f, n = role[:-1], int(role[-1])
                parent = "wrist" if n == 1 else f + str(n - 1)
                child = m.get(f + str(n + 1))
                children = rig.nodes[i].get("children", [])
                if child is None and len(children) == 1:
                    child = children[0]
                y = (
                    rig.world[child][:3, 3] - point(role)
                    if child is not None
                    else point(role) - point(parent)
                    if parent in m
                    else world[:, 1]
                )
                x = np.cross(y, palm[:, 2]) if f == "thumb" else palm[:, 0]
                try:
                    target = basis(x, y)
                except ValueError:
                    target = world
            self.transforms[role] = (rest, world.T @ target, parent)
            if role == "wrist":
                self.palm_rest = (rest, world, target)

    def absolute_wrist(self, now):
        """Wrist local rotation (under the rest parent) that gives the rig the observed palm."""
        rest, world, palm0 = self.palm_rest
        turn = self.view @ now["wrist"] @ palm0.T
        return rest @ world.T @ turn @ world

    def solve(self, points):
        now = frames(points)
        result = {}
        for role, (rest, change, parent) in self.transforms.items():
            if role == "wrist" and self.absolute:
                result[role] = R.from_matrix(self.absolute_wrist(now)).as_quat().tolist()
                continue
            delta = self.reference[role].T
            if parent:
                delta = delta @ self.reference[parent] @ now[parent].T
            delta = delta @ now[role]
            result[role] = (
                R.from_matrix(rest @ change @ delta @ change.T).as_quat().tolist()
            )
        return result
