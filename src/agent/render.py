"""Pictures of the result: the exported GLB itself, seen by the camera that shot the video."""

import json
import struct

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial.transform import Rotation as R
from scipy.spatial.transform import Slerp

from src.arm import camera
from src.core import rig

CELL = 320
FINGERS = ("thumb", "index", "middle", "ring", "pinky")
COLORS = {"thumb": "#ff6b6b", "index": "#ffd93d", "middle": "#6bff95", "ring": "#4dd2ff", "pinky": "#d28bff"}
BONE = "#c8c8c8"
WIDTHS = {"VEC3": 3, "VEC4": 4, "SCALAR": 1}


class Pose:
    """World positions of the nodes of an animated GLB at any time (last animation, linear)."""

    def __init__(self, data):
        doc, blob = rig.unpack(data)[:2]
        self.nodes = doc["nodes"]
        self.parent = {c: i for i, n in enumerate(self.nodes) for c in n.get("children", [])}
        self.tracks = {}
        animation = doc["animations"][-1]
        for channel in animation["channels"]:
            sampler = animation["samplers"][channel["sampler"]]
            key = channel["target"]["node"], channel["target"]["path"]
            self.tracks[key] = (read(doc, blob, sampler["input"])[:, 0], read(doc, blob, sampler["output"]))

    def value(self, node, path, default, time):
        if (node, path) not in self.tracks:
            return np.asarray(self.nodes[node].get(path, default), float)
        times, values = self.tracks[node, path]
        time = float(np.clip(time, times[0], times[-1]))
        if path == "rotation" and len(times) > 1:
            return Slerp(times, R.from_quat(values))(time).as_quat()
        return np.array([np.interp(time, times, values[:, k]) for k in range(values.shape[1])])

    def local(self, node, time):
        n = self.nodes[node]
        if "matrix" in n and not any((node, p) in self.tracks for p in ("translation", "rotation", "scale")):
            return np.array(n["matrix"], float).reshape(4, 4).T
        m = np.eye(4)
        m[:3, :3] = R.from_quat(self.value(node, "rotation", [0, 0, 0, 1], time)).as_matrix() * self.value(node, "scale", [1, 1, 1], time)
        m[:3, 3] = self.value(node, "translation", [0, 0, 0], time)
        return m

    def world(self, time):
        done = {}

        def of(node):
            if node not in done:
                up = self.parent.get(node)
                done[node] = self.local(node, time) if up is None else of(up) @ self.local(node, time)
            return done[node]

        return lambda node: of(node)[:3, 3]


def read(doc, blob, index):
    a = doc["accessors"][index]
    view = doc["bufferViews"][a["bufferView"]]
    width = WIDTHS[a["type"]]
    offset = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    if a["componentType"] != 5126 or view.get("byteStride", width * 4) != width * 4:
        raise ValueError("Unsupported animation encoding in the exported GLB")
    return np.array(struct.unpack_from(f"<{a['count'] * width}f", blob, offset), float).reshape(a["count"], width)


def chains(pose, at, mapping):
    """finger -> world points from the wrist to the tip."""
    out = {}
    children = {i: n.get("children", []) for i, n in enumerate(pose.nodes)}
    for finger in FINGERS:
        joints = [mapping[f"{finger}{i}"] for i in (1, 2, 3) if f"{finger}{i}" in mapping]
        if not joints:
            continue
        points = [at(mapping["wrist"])] + [at(j) for j in joints]
        tip = children[joints[-1]]
        if tip:
            points.append(at(tip[0]))
        elif len(points) > 2:
            points.append(points[-1] + (points[-1] - points[-2]) * 0.8)
        out[finger] = np.array(points)
    return out


def arm_points(pose, at, mapping, arm):
    """shoulder -> elbow -> wrist of the mapped arm chain, when the rig has one."""
    by_role = {row["role"]: row for row in arm or []}
    ids = []
    for role in ("upperarm", "forearm"):
        row = by_role.get(role) or {}
        node = row.get("id") if row.get("id") is not None else row.get("suggested")
        if node is not None:
            ids.append(node)
    return np.array([at(i) for i in ids] + [at(mapping["wrist"])]) if len(ids) == 2 else None


def draw(panel, polylines, view, pad=24):
    """Orthographic drawing. view maps world points to (right, up); the framing fits them all."""
    pen = ImageDraw.Draw(panel)
    flat = [(view(points), color, width) for points, color, width in polylines]
    every = np.concatenate([p for p, _, _ in flat])
    low, high = every.min(axis=0), every.max(axis=0)
    scale = (CELL - 2 * pad) / max(float((high - low).max()), 1e-6)
    middle = (low + high) / 2
    for points, color, width in flat:
        xy = [(CELL / 2 + (x - middle[0]) * scale, CELL / 2 - (y - middle[1]) * scale) for x, y in points]
        pen.line(xy, fill=color, width=width, joint="curve")
        for x, y in xy:
            pen.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)


def body_axes(data, mapping, side):
    doc = rig.unpack(data)[0]
    return camera.body_axes(rig.Rig(doc), mapping, side)[0]


def result_panels(data, mapping, arm_rows, side, view_kind, roll, pitch, time):
    """(hand as the video camera sees it, whole arm seen from the character's right side)."""
    pose = Pose(data)
    at = pose.world(time)
    axes = body_axes(data, mapping, side)
    to_camera = camera.camera_to_rig(axes, view_kind, roll, pitch).T
    hand = chains(pose, at, mapping)
    seen = Image.new("RGB", (CELL, CELL), "#111418")
    draw(seen, [(p, COLORS[f], 4) for f, p in hand.items()], lambda p: p @ to_camera.T[:, :2])
    right, up, forward = axes
    whole = [(p, COLORS[f], 3) for f, p in hand.items()]
    arm = arm_points(pose, at, mapping, arm_rows)
    if arm is not None:
        whole.append((arm, BONE, 4))
    side_view = Image.new("RGB", (CELL, CELL), "#111418")
    draw(side_view, whole, lambda p: np.column_stack((p @ forward, p @ up)))
    return seen, side_view


def tracked_panel(hands, width, height, picture, mirrored):
    """The detected landmarks, around the hand. `picture` adds the video pixels behind them."""
    panel = Image.new("RGB", (CELL, CELL), "#111418")
    if not hands:
        ImageDraw.Draw(panel).text((CELL / 2 - 70, CELL / 2), "no hand detected", fill="white", font_size=18)
        if picture:
            panel = picture.copy()
            panel.thumbnail((CELL, CELL))
            panel = panel.crop((0, 0, CELL, CELL))
        return panel.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if picture and mirrored else panel
    points = [np.array([[p[0] * width, p[1] * height] for p in h["image"]]) for h in hands]
    every = np.concatenate(points)
    center = (every.min(axis=0) + every.max(axis=0)) / 2
    half = float((every.max(axis=0) - every.min(axis=0)).max()) * 0.62 + 4
    if picture:
        box = [int(v) for v in (*(center - half), *(center + half))]
        panel = picture.crop(box).resize((CELL, CELL))
    pen = ImageDraw.Draw(panel)
    for hand in points:
        xy = (hand - center + half) * CELL / (2 * half)
        for f, finger in enumerate(FINGERS):
            line = [tuple(xy[0])] + [tuple(p) for p in xy[1 + 4 * f : 5 + 4 * f]]
            pen.line(line, fill=COLORS[finger], width=3)
    return panel.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if mirrored else panel


def sheet(rows):
    """rows: [(caption, [panel, ...])] -> one image."""
    columns = max(len(panels) for _, panels in rows)
    out = Image.new("RGB", (columns * (CELL + 4), len(rows) * (CELL + 30)), "#000000")
    pen = ImageDraw.Draw(out)
    for y, (caption, panels) in enumerate(rows):
        top = y * (CELL + 30)
        pen.text((8, top + 6), caption, fill="white", font_size=16)
        for x, panel in enumerate(panels):
            out.paste(panel, (x * (CELL + 4), top + 30))
    return out


def report_header(response):
    return json.loads(response.headers.get("X-HandMotion-Report", "{}"))
