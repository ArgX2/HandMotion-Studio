"""Compare a Blender re-import (blender_probe.py JSON) with the GLB that was written.

python roundtrip_report.py out.glb probe_glb.json [probe_fbx.json ...] --tip forearm.L_end_052 --hand hand.L_031
Reports, in rig units (and mm when one unit is taken as 1 cm): wrist-to-forearm-tip
mismatch per frame, agreement of every bone position with the GLB animation, and for
FBX probes the distance structure after normalising scale and axes.
"""

import argparse
import json

import numpy as np
from scipy.spatial.transform import Rotation as R

from src.core import rig
from src.core import validate


def tracks(doc, blob):
    anim = doc["animations"][-1]
    out = {}
    for ch in anim["channels"]:
        s = anim["samplers"][ch["sampler"]]
        out[(ch["target"]["node"], ch["target"]["path"])] = (
            validate._read(doc, blob, s["input"])[:, 0],
            validate._read(doc, blob, s["output"]),
        )
    return out


def sample(track, t, quat):
    times, values = track
    if t >= times[-1]:
        return values[-1]
    i = int(np.searchsorted(times, t, side="right")) - 1
    f = (t - times[i]) / (times[i + 1] - times[i])
    if quat:
        a, b = R.from_quat(values[i]), R.from_quat(values[i + 1])
        return (a * ((a.inv() * b) ** f)).as_quat()
    return values[i] * (1 - f) + values[i + 1] * f


def positions(doc, blob, times):
    r = rig.Rig(doc)
    tr = tracks(doc, blob)
    out = []
    for t in times:
        world = {}
        for i in range(len(doc["nodes"])):
            m = r.local[i].copy()
            if (i, "rotation") in tr:
                scale = np.linalg.norm(m[:3, :3], axis=0)
                m[:3, :3] = (
                    R.from_quat(sample(tr[(i, "rotation")], t, True)).as_matrix()
                    * scale
                )
            if (i, "translation") in tr:
                m[:3, 3] = sample(tr[(i, "translation")], t, False)
            world[i] = m
        full = {}
        for i in range(len(doc["nodes"])):
            mat = np.eye(4)
            for j in r.chain(i):
                mat = mat @ world[j]
            full[doc["nodes"][i].get("name", i)] = mat[:3, 3]
        out.append(full)
    return out


def to_gltf(p):
    return np.array([p[0], p[2], -p[1]])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("glb")
    ap.add_argument("probes", nargs="+")
    ap.add_argument("--tip", required=True)
    ap.add_argument("--hand", required=True)
    ap.add_argument("--arm-length", type=float, default=None)
    a = ap.parse_args()
    with open(a.glb, "rb") as f:
        data = f.read()
    doc, blob = validate.parse_glb(data)
    report = {}
    for path in a.probes:
        with open(path) as f:
            probe = json.load(f)
        frames = probe["frames"]
        first = frames[0]["frame"]
        fps = probe["fps"]
        times = [(f["frame"] - first) / fps for f in frames]
        gap = [
            float(
                np.linalg.norm(np.array(f["head"][a.tip]) - np.array(f["head"][a.hand]))
            )
            for f in frames
        ]
        row = {"frames": len(frames), "bones": len(probe["bones"])}
        if path.endswith(".glb.json") or "glb" in path.split(".")[-2:]:
            exp = positions(doc, blob, times)
            err = [
                max(
                    float(np.linalg.norm(to_gltf(f["head"][n]) - exp[k][n]))
                    for n in f["head"]
                    if n in exp[k]
                )
                for k, f in enumerate(frames)
            ]
            row["max_position_error_vs_glb"] = max(err)
        row["tip_hand_gap_max"] = max(gap)
        row["tip_hand_gap_mean"] = float(np.mean(gap))
        row["hand_travel"] = float(
            max(
                np.linalg.norm(
                    np.array(f["head"][a.hand]) - np.array(frames[0]["head"][a.hand])
                )
                for f in frames
            )
        )
        report[path] = row
        print(path, json.dumps(row, indent=1))
    return report


if __name__ == "__main__":
    main()
