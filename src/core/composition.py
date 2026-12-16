"""Preserve original animation data and splice only selected local rotation curves."""

from copy import deepcopy

import numpy as np
from pydantic import BaseModel, Field
from scipy.spatial.transform import Rotation

from src.core import motion


class Composite(BaseModel):
    animation: int = Field(ge=0)
    insert: float = Field(default=0, ge=0, allow_inf_nan=False)
    weight: float = Field(default=1, ge=0, le=1)
    fadeIn: float = Field(default=0.1, ge=0, allow_inf_nan=False)
    fadeOut: float = Field(default=0.1, ge=0, allow_inf_nan=False)


def animations(doc):
    entries = []
    for i, anim in enumerate(doc.get("animations", [])):
        duration = max(
            (doc["accessors"][s["input"]]["max"][0] for s in anim["samplers"]),
            default=0,
        )
        entries.append(
            {
                "index": i,
                "name": anim.get("name", f"Animation {i}"),
                "duration": duration,
            }
        )
    return entries


def read(doc, blob, index, width):
    acc = doc["accessors"][index]
    if (
        "sparse" in acc
        or acc["componentType"] != 5126
        or acc["type"] != ("SCALAR" if width == 1 else "VEC4")
    ):
        raise ValueError("Expected dense float animation data")
    view = doc["bufferViews"][acc["bufferView"]]
    offset = acc.get("byteOffset", 0)
    stride = view.get("byteStride", 4 * width)
    n = acc["count"]
    if (
        n < 1
        or offset < 0
        or stride < width * 4
        or offset + (n - 1) * stride + width * 4 > view["byteLength"]
    ):
        raise ValueError("Invalid animation buffer")
    arr = np.ndarray(
        (n, width),
        dtype="<f4",
        buffer=blob,
        offset=view.get("byteOffset", 0) + offset,
        strides=(stride, 4),
    ).astype(float)
    if not np.isfinite(arr).all():
        raise ValueError("Invalid animation values")
    return arr.reshape(-1) if width == 1 else arr


def evaluate(times, values, t):
    i = np.searchsorted(times, t, side="right")
    if i == 0:
        return values[0]
    if i == len(times):
        return values[-1]
    return motion.blend(
        values[i - 1], values[i], (t - times[i - 1]) / (times[i] - times[i - 1])
    )


def rotation_curve(doc, blob, animation, node, rest):
    for ch in animation["channels"]:
        target = ch["target"]
        if target.get("node") == node and target["path"] == "rotation":
            sampler = animation["samplers"][ch["sampler"]]
            if sampler.get("interpolation", "LINEAR") != "LINEAR":
                raise ValueError("Selected bone needs a LINEAR rotation track")
            times = read(doc, blob, sampler["input"], 1)
            data = read(doc, blob, sampler["output"], 4)
            if len(times) != len(data) or np.any(np.diff(times) <= 0):
                raise ValueError("Invalid rotation keys")
            return times, data
    return np.array([0.0]), np.array([rest])


def compose(doc, blob, m, result, options, rest):
    entries = animations(doc)
    if options.animation >= len(entries):
        raise ValueError("Unknown base animation")
    duration = entries[options.animation]["duration"]
    base = doc["animations"][options.animation]
    start = float(np.float32(options.insert))
    end = float(np.float32(options.insert + result["duration"]))
    if end > duration or end <= start:
        raise ValueError("Insertion must fit inside base animation")
    rows = result["frames"]
    if any(row["rotations"] is None for row in rows):
        raise ValueError("Resolve missing poses before composing")
    samples = np.array(
        [options.insert + row["time"] for row in rows], dtype="f4"
    ).astype(float)
    if np.any(np.diff(samples) <= 0) or samples[-1] >= end:
        raise ValueError("Insufficient timestamp precision")
    tracks = []
    for k, role in enumerate(rows[0]["rotations"]):
        node = m[role]
        times, original = rotation_curve(doc, blob, base, node, rest[k])
        source = np.array([row["rotations"][role] for row in rows])
        keys = set(times) | set(samples) | {end}
        # A hard cut needs a guard at the adjacent representable GLB time.
        if not options.fadeIn and start > 0:
            keys.add(float(np.nextafter(np.float32(start), np.float32(0))))
        if not options.fadeOut:
            keys.add(float(np.nextafter(np.float32(end), np.float32(start))))
        for t in (start + options.fadeIn, end - options.fadeOut):
            if start < t < end:
                keys.add(float(np.float32(t)))
        rotations = []
        ordered = sorted(keys)
        for t in ordered:
            q = evaluate(times, original, t)
            if start <= t < end:
                weight = options.weight * min(
                    1,
                    (t - start) / options.fadeIn if options.fadeIn else 1,
                    (end - t) / options.fadeOut if options.fadeOut else 1,
                )
                q = motion.blend(q, evaluate(samples, source, t), weight)
            if rotations and np.dot(q, rotations[-1]) < 0:
                q = -q
            rotations.append(np.asarray(q, dtype="f4").tolist())
        tracks.append(
            {"role": role, "node": node, "times": ordered, "rotations": rotations}
        )
        keyed = dict(zip(ordered, rotations))
        for row, t in zip(rows, samples):
            q = keyed[t]
            row["rotations"][role] = q
            row["axes"][role] = Rotation.from_quat(q).as_matrix().T.tolist()
    result["composite"] = {
        "animation": options.animation,
        "duration": duration,
        "insert": start,
        "end": end,
        "tracks": tracks,
    }


def export(doc, blob, preview):
    anim = deepcopy(doc["animations"][preview["animation"]])
    anim["name"] = "HandMotion Composite"
    buf = motion.Buffer(doc, blob)
    for track in preview["tracks"]:
        node = track["node"]
        motion.ensure_trs(doc["nodes"][node])
        target = {"node": node, "path": "rotation"}
        channel = next(
            (
                c
                for c in anim["channels"]
                if c["target"].get("node") == node and c["target"]["path"] == "rotation"
            ),
            None,
        )
        if channel is None:
            channel = {"target": target}
            anim["channels"].append(channel)
        # A sampler can be shared by an unrelated bone. Never mutate it.
        channel["sampler"] = len(anim["samplers"])
        anim["samplers"].append(
            {
                "input": buf.add(track["times"], "SCALAR"),
                "output": buf.add(track["rotations"], "VEC4"),
                "interpolation": "LINEAR",
            }
        )
    doc["animations"].append(anim)
    return buf.pack()
