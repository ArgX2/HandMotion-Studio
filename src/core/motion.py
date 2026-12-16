import numpy as np
from scipy.spatial.transform import Rotation as R

from src.core import rig


def blend(a, b, t):
    t = np.asarray(t, float)
    if np.ndim(a) > 1:
        t = t.reshape(-1, 1)  # one fraction or one per joint
    a, b = R.from_quat(a), R.from_quat(b)
    return (a * R.from_rotvec((a.inv() * b).as_rotvec() * t)).as_quat()


CUT = (20.0, 2.0)  # Hz at rest for strength 0 and 1
BETA = 0.2  # cutoff added per rad/s of joint speed
GAP_MS = 80  # a missing stretch up to this long is always bridged
RUN_LIMIT = 6  # longer deviating stretches are real motion, not outliers


def angles(a, b):
    """Per-joint angle in radians between two (K,4) quaternion arrays."""
    return 2 * np.arccos(np.clip(np.abs((a * b).sum(axis=1)), 0, 1))


def reject_outliers(values, strength):
    """Indices whose pose departs from the neighbouring frames far more than usual.

    The score is the mean joint angle between a frame and the median of the
    frames around it. Flagged runs longer than RUN_LIMIT are kept: sustained
    change is movement. Returns a set of indices to treat as missing.
    """
    if strength <= 0:
        return set()
    idx = [i for i, v in enumerate(values) if v is not None]
    score = {}
    for i in idx:
        near = [
            values[j]
            for j in range(i - 3, i + 4)
            if j != i and 0 <= j < len(values) and values[j] is not None
        ]
        if len(near) < 2:
            continue
        aligned = [
            np.where((n * values[i]).sum(1, keepdims=True) < 0, -n, n) for n in near
        ]
        ref = np.median(
            aligned, axis=0
        )  # a median keeps one spike from dragging its neighbours
        ref = ref / np.linalg.norm(ref, axis=1, keepdims=True)
        score[i] = float(np.degrees(angles(values[i], ref)).mean())
    if len(score) < 8:
        return set()
    s = np.array(list(score.values()))
    mid = np.median(s)
    spread = 1.4826 * np.median(np.abs(s - mid)) + 1e-6
    limit = max(mid + (10 - 8 * min(strength, 1)) * spread, 25 - 15 * min(strength, 1))
    flagged = sorted(i for i, v in score.items() if v > limit)
    keep = set()
    run = []
    for i in [*flagged, None]:
        if run and (i is None or i != run[-1] + 1):
            if len(run) <= RUN_LIMIT:
                keep.update(run)
            run = []
        if i is not None:
            run.append(i)
    return keep


def one_euro(values, times, strength):
    """Speed-adaptive smoothing of every joint rotation, run both ways so it adds no lag.

    Slow, shaky parts get a low cutoff; fast movement raises the cutoff so taps
    keep their shape. strength 0 returns the input; 1 is heavy.
    """
    idx = [i for i, v in enumerate(values) if v is not None]
    if strength <= 0 or len(idx) < 3:
        return values
    cutoff = CUT[0] * (CUT[1] / CUT[0]) ** min(strength, 1)
    beta = BETA

    def sweep(order):
        out = {}
        prev = state = None
        rate = 0.0
        for i in order:
            q = values[i]
            if prev is None:
                state = q
            else:
                dt = abs(times[i] - times[prev[0]]) or 1e-3
                q = np.where((q * state).sum(1, keepdims=True) < 0, -q, q)
                speed = angles(prev[1], q) / dt
                rate = rate + (1 / (1 + 1 / (2 * np.pi * 1.0 * dt))) * (speed - rate)
                fc = cutoff + beta * rate
                alpha = 1 / (1 + 1 / (2 * np.pi * fc * dt))
                state = blend(state, q, alpha)
            prev = (i, q)
            out[i] = state
        return out

    fwd = sweep(idx)
    back = sweep(idx[::-1])
    out = values.copy()
    for i in idx:
        b = np.where((back[i] * fwd[i]).sum(1, keepdims=True) < 0, -back[i], back[i])
        out[i] = blend(fwd[i], b, 0.5)
    return out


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
    original = values.copy()
    rejected = reject_outliers(values, getattr(clip, "outliers", 0))
    for i in rejected:
        values[i] = None
    limit = max(GAP_MS, getattr(clip, "gap_limit_ms", GAP_MS)) / 1000 + 1e-8
    filled = set()
    long = set()
    held = set()
    edge_hold = getattr(clip, "edge_hold", False)
    i = 0
    while i < len(values):
        if values[i] is not None:
            i += 1
            continue
        left = i - 1
        while i < len(values) and values[i] is None:
            i += 1
        span = times[i] - times[left + 1] if i < len(values) else None
        if left >= 0 and i < len(values) and span <= limit:
            for j in range(left + 1, i):
                filled.add(j)
                if span > GAP_MS / 1000 + 1e-8:
                    long.add(j)
                values[j] = blend(
                    values[left],
                    values[i],
                    (times[j] - times[left]) / (times[i] - times[left]),
                )
        else:
            for j in range(left + 1, i):
                if j in rejected:
                    values[j] = original[
                        j
                    ]  # nothing to bridge with: keep the observation
            if (
                edge_hold
                and (left < 0 or i >= len(values))
                and any(v is not None for v in values)
            ):
                # A stretch at the very start or end has no second pose to bridge
                # with: keep the nearest detected pose instead of calling it lost.
                src = values[i] if left < 0 else values[left]
                for j in range(left + 1, i):
                    if values[j] is None:
                        values[j] = src
                        held.add(j)
            if any(values[j] is None for j in range(left + 1, i)):
                a = next(j for j in range(left + 1, i) if values[j] is None)
                b = max(j for j in range(left + 1, i) if values[j] is None)
                warnings.append(
                    f"Missing frames {rows[a]['frame']}..{rows[b]['frame']}"
                )
    rejected -= {j for j in rejected if j not in filled}
    if long:
        warnings.append(
            f"{len(long)} frames in gaps longer than {GAP_MS} ms were estimated by interpolation"
        )
    if held:
        warnings.append(
            f"{len(held)} frames before the first or after the last detection keep the nearest detected pose"
        )
    values = one_euro(values, times, getattr(clip, "denoise", 0))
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
                "uncertain": i in long,
                "rejected": i in rejected,
                "held": i in held,
            }
        )
    return {
        "duration": float(duration),
        "fps": clip.fps,
        "count": count,
        "frames": frames,
        "warnings": warnings,
        "interpolated": sum(f["interpolated"] for f in frames),
        "uncertain": sum(f["uncertain"] for f in frames),
        "rejected": sum(f["rejected"] for f in frames),
        "held": sum(f["held"] for f in frames),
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
