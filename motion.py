import numpy as np
from scipy.spatial.transform import Rotation as R

import rig


def blend(a, b, t):
    a, b = R.from_quat(a), R.from_quat(b)
    return (a * ((a.inv() * b) ** float(t))).as_quat()


def process(rows, clip, rest, warnings):
    start = rows[0]["time"]
    times = np.array([row["time"] - start for row in rows])
    duration = times[-1] + rows[-1]["duration"]
    count = max(1, int(np.ceil(duration * clip.fps - 1e-8)))
    samples = np.arange(count) / clip.fps
    indices = np.searchsorted(times, samples + 1e-10, side="right") - 1
    values = [
        np.array([row["rotations"][k] for k in clip.selected])
        if row["rotations"]
        else None
        for row in rows
    ]
    filled = set()
    i = 0
    while i < len(values):
        if values[i] is not None:
            i += 1
            continue
        left = i - 1
        while i < len(values) and values[i] is None:
            i += 1
        if left >= 0 and i < len(values) and times[i] - times[left + 1] <= 0.080000001:
            for j in range(left + 1, i):
                filled.add(j)
                values[j] = blend(
                    values[left],
                    values[i],
                    (times[j] - times[left]) / (times[i] - times[left]),
                )
        else:
            warnings.append(
                f"Missing frames {rows[left + 1]['frame']}..{rows[i - 1]['frame']}"
            )
    smooth = values.copy()
    for i in range(1, len(values) - 1):
        a, b, c = values[i - 1 : i + 2]
        if clip.smoothing and all(x is not None for x in (a, b, c)):
            smooth[i] = blend(
                b,
                blend(a, c, (times[i] - times[i - 1]) / (times[i + 1] - times[i - 1])),
                clip.smoothing,
            )
    frames = []
    last = None
    for t, i in zip(samples, indices):
        q = smooth[i]
        missing = q is None
        if missing:
            if clip.gap == "hold":
                q = last
            elif clip.gap == "rest":
                q = rest
        elif i + 1 < len(times) and smooth[i + 1] is not None:
            q = blend(
                q, smooth[i + 1], max(0, (t - times[i]) / (times[i + 1] - times[i]))
            )
        rotations = axes = None
        if q is not None:
            if last is not None:
                q = np.where((q * last).sum(axis=1, keepdims=True) < 0, -q, q)
            rotations = dict(zip(clip.selected, q.tolist()))
            axes = dict(
                zip(
                    clip.selected,
                    R.from_quat(q).as_matrix().transpose(0, 2, 1).tolist(),
                )
            )
            last = q
        frames.append(
            {
                "time": float(t),
                "rotations": rotations,
                "axes": axes,
                "missing": missing,
                "interpolated": i in filled,
            }
        )
    return {
        "duration": float(duration),
        "fps": clip.fps,
        "count": count,
        "frames": frames,
        "warnings": warnings,
        "interpolated": sum(f["interpolated"] for f in frames),
        "settings": clip.model_dump(),
        "space": "parent-local glTF right-handed +Y up +Z forward, meters; XYZW; axes X,Y,Z in parent space",
    }


class Buffer:
    def __init__(self, doc, blob):
        self.doc = doc
        self.blob = bytearray(blob)

    def add(self, data, kind):
        arr = np.asarray(data, dtype="<f4")
        views = self.doc.setdefault("bufferViews", [])
        accessors = self.doc.setdefault("accessors", [])
        self.blob.extend(bytes(-len(self.blob) % 4))
        views.append(
            {"buffer": 0, "byteOffset": len(self.blob), "byteLength": arr.nbytes}
        )
        self.blob.extend(arr.tobytes())
        acc = {
            "bufferView": len(views) - 1,
            "componentType": 5126,
            "type": kind,
            "count": len(arr),
        }
        if kind == "SCALAR":
            acc.update(min=[float(arr.min())], max=[float(arr.max())])
        accessors.append(acc)
        return len(accessors) - 1

    def pack(self):
        self.doc.setdefault("buffers", [{}])[0]["byteLength"] = len(self.blob)
        return rig.pack(self.doc, self.blob)


def ensure_trs(node):
    if "matrix" in node:
        mat = np.asarray(node.pop("matrix")).reshape(4, 4).T
        node.update(
            translation=mat[:3, 3].tolist(),
            rotation=R.from_matrix(rig.orientation(mat)).as_quat().tolist(),
            scale=np.linalg.norm(mat[:3, :3], axis=0).tolist(),
        )


def animate(doc, blob, m, result, extra=None):
    rows = result["frames"]
    if any(row["rotations"] is None for row in rows):
        raise ValueError(
            "Resolve missing poses first. Hold requires a valid initial pose."
        )
    buf = Buffer(doc, blob)
    times = buf.add([r["time"] for r in rows] + [result["duration"]], "SCALAR")
    channels = []
    samplers = []
    for role in rows[0]["rotations"]:
        idx = m[role]
        node = doc["nodes"][idx]
        ensure_trs(node)
        output = buf.add([r["rotations"][role] for r in [*rows, rows[-1]]], "VEC4")
        channels.append(
            {"sampler": len(samplers), "target": {"node": idx, "path": "rotation"}}
        )
        samplers.append({"input": times, "output": output, "interpolation": "LINEAR"})
    if extra:
        more_channels, more_samplers = extra(buf, times)
        for ch in more_channels:
            ch["sampler"] += len(samplers)
        channels += more_channels
        samplers += more_samplers
    doc.setdefault("animations", []).append(
        {
            "name": "HandMotion",
            "channels": channels,
            "samplers": samplers,
            "extras": {
                "roles": list(rows[0]["rotations"]),
                "samples": result["count"],
                "fps": result["fps"],
            },
        }
    )
    return buf.pack()


def standard_glb():
    doc = rig.standard()
    r = rig.Rig(doc)
    buf = Buffer(doc, b"")
    # One rigid triangle per segment keeps the standard skeleton importable as a skin.
    positions = []
    joints = []
    for i, node in enumerate(doc["nodes"]):
        if not node.get("children"):
            continue
        p = r.world[i][:3, 3]
        q = r.world[node["children"][0]][:3, 3]
        positions.extend([p + [-0.004, 0, 0], p + [0.004, 0, 0], q])
        joints.extend([[i, 0, 0, 0]] * 3)
    pos = buf.add(positions, "VEC3")
    doc["accessors"][pos].update(
        min=np.min(positions, axis=0).tolist(), max=np.max(positions, axis=0).tolist()
    )
    weights = buf.add([[1, 0, 0, 0]] * len(joints), "VEC4")
    joint = buf.add(joints, "VEC4")
    view = doc["bufferViews"][-1]
    buf.blob[view["byteOffset"] :] = np.asarray(joints, dtype="<u2").tobytes()
    view["byteLength"] = len(joints) * 8
    doc["accessors"][joint]["componentType"] = 5123
    ibm = buf.add([np.linalg.inv(w).T.flatten() for w in r.world], "MAT4")
    doc["skins"] = [
        {"joints": list(range(len(r.world))), "skeleton": 0, "inverseBindMatrices": ibm}
    ]
    doc["meshes"] = [
        {
            "primitives": [
                {
                    "attributes": {
                        "POSITION": pos,
                        "JOINTS_0": joint,
                        "WEIGHTS_0": weights,
                    },
                    "material": 0,
                }
            ]
        }
    ]
    doc["materials"] = [{"doubleSided": True}]
    doc["scenes"][0]["nodes"].append(len(r.world))
    doc["nodes"].append({"name": "Standard", "skin": 0, "mesh": 0})
    return buf.pack()
