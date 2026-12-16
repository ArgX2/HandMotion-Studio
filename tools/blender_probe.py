"""Dump an imported rig and its animation to JSON for round-trip checks.

Run with Blender --background --factory-startup --python-exit-code 1 --python blender_probe.py -- in.(glb|fbx) out.json fps
Per sampled frame: pose-bone head positions in Blender world space and local rotations.
"""

import json
import sys

import bpy

source, target, fps = sys.argv[-3:]
bpy.ops.wm.read_factory_settings(use_empty=True)  # no default cube, light or camera
scene = bpy.context.scene
scene.render.fps = int(fps)
if source.lower().endswith(".fbx"):
    bpy.ops.import_scene.fbx(filepath=source)
else:
    bpy.ops.import_scene.gltf(filepath=source, guess_original_bind_pose=False)
arms = [o for o in scene.objects if o.type == "ARMATURE"]
arm = max(arms, key=lambda o: len(o.data.bones))
action = arm.animation_data.action if arm.animation_data else None
first, last = (
    (int(action.frame_range[0]), int(action.frame_range[1])) if action else (0, 0)
)
out = {
    "bones": {b.name: b.parent.name if b.parent else None for b in arm.data.bones},
    "unit_scale": scene.unit_settings.scale_length,
    "armature_scale": list(arm.matrix_world.to_scale()),
    "frame_range": [first, last],
    "fps": scene.render.fps,
    "frames": [],
    "meshes": sum(o.type == "MESH" for o in scene.objects),
}
for f in range(first, last + 1):
    scene.frame_set(f)
    row = {"frame": f, "head": {}, "rot": {}}
    for pb in arm.pose.bones:
        head = arm.matrix_world @ pb.head
        row["head"][pb.name] = [head.x, head.y, head.z]
        q = pb.matrix_basis.to_quaternion()
        row["rot"][pb.name] = [q.x, q.y, q.z, q.w]
    out["frames"].append(row)
with open(target, "w") as f:
    json.dump(out, f)
