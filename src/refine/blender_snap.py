"""Make the rebuilt snap of a .blend easy to edit: thin the finger keys and mark the phases.

Run with Blender --background file.blend --python-exit-code 1 --python blender_snap.py -- spec.json
spec: {"bones": [...], "ranges": [{"first", "last", "keep": [...], "marks": {name: frame}}], "error": degrees}
Only the "_edit" action changes. Inside the ranges a finger key goes when a straight line between
its neighbours stays within `error`; the "_baked" action keeps every frame.
"""

import json
import math
import sys

import bpy

spec = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf8"))
scene = bpy.context.scene
armature = next(o for o in scene.objects if o.type == "ARMATURE" and o.animation_data and o.animation_data.action)
action = armature.animation_data.action
if not action.name.endswith("_edit"):
    raise SystemExit("The editable action is missing")
if hasattr(action, "fcurves"):
    curves = action.fcurves
else:  # layered actions
    slot = armature.animation_data.action_slot
    curves = [c for layer in action.layers for strip in layer.strips for bag in [strip.channelbag(slot)] if bag for c in bag.fcurves]

bones = {}
for curve in curves:
    for name in spec["bones"]:
        if curve.data_path == f'pose.bones["{name}"].rotation_quaternion':
            bones.setdefault(name, []).append(curve)
if len(bones) != len(spec["bones"]):
    raise SystemExit("Bones without rotation keys: " + ", ".join(set(spec["bones"]) - set(bones)))
scene.timeline_markers.clear()
before = after = 0
limit = math.sin(math.radians(spec["error"]) / 2)  # quaternion chord of that angle
for group in bones.values():
    group.sort(key=lambda c: c.array_index)
    frames = [round(p.co.x) for p in group[0].keyframe_points]
    rows = list(zip(*[[p.co.y for p in c.keyframe_points] for c in group]))
    gone = set()

    def thin(a, b):
        worst, at = 0.0, None
        for i in range(a + 1, b):
            w = (frames[i] - frames[a]) / (frames[b] - frames[a])
            miss = math.dist(rows[i], [x + (y - x) * w for x, y in zip(rows[a], rows[b])])
            if miss > worst:
                worst, at = miss, i
        if at is None or worst <= limit:
            gone.update(range(a + 1, b))
        else:
            thin(a, at)
            thin(at, b)

    for part in spec["ranges"]:
        inside = [i for i, f in enumerate(frames) if part["first"] <= f <= part["last"]]
        stops = [inside[0], *[i for i in inside if frames[i] in part["keep"]], inside[-1]]
        for a, b in zip(stops, stops[1:]):
            if b > a:
                thin(a, b)
        before += len(inside)
        after += len([i for i in inside if i not in gone])
    for curve in group:
        for i in sorted(gone, reverse=True):
            curve.keyframe_points.remove(curve.keyframe_points[i], fast=True)
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
        curve.update()
for part in spec["ranges"]:
    for name, frame in part["marks"].items():
        scene.timeline_markers.new(name, frame=frame)
bpy.ops.wm.save_mainfile(compress=True)
print(f"KEYS {before} {after}")
