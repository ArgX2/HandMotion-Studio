"""Compare the two imported Actions and the API preview at 60 fps."""

import json
import math
from pathlib import Path

import bpy
from mathutils import Quaternion

folder = Path(__file__).resolve().parent.parent / ".data" / "T10"
preview = json.loads((folder / "preview.json").read_bytes())
scene = bpy.context.scene
scene.render.fps = 60
bpy.ops.import_scene.gltf(filepath=str(folder / "combined.glb"))
arm = next(obj for obj in scene.objects if obj.type == "ARMATURE")
anim = arm.animation_data
anim.use_nla = False
print(list(bpy.data.actions.keys()))
names = {f"index_0{i}_r": f"index{i}" for i in range(1, 4)}


def sample(prefix):
    anim.action = next(a for a in bpy.data.actions if a.name.startswith(prefix))
    anim.action_slot = anim.action.slots[0]
    assert abs(anim.action.frame_range[1] - 240) < 0.01
    result = []
    for i in range(241):
        scene.frame_set(i)
        result.append({b.name: b.matrix_basis.copy() for b in arm.pose.bones})
    return result


original = sample("ArmBase")
combined = sample("HandMotion")
for bone in ("forearm_r", "hand_r", "middle_01_r"):
    assert original[120][bone] != original[0][bone]
max_pose = max_angle = max_outside = 0


def angle(a, b):
    q = a.inverted() @ b
    return math.degrees(2 * math.atan2(math.hypot(q.x, q.y, q.z), abs(q.w)))


for i, row in enumerate(combined):
    for bone, mat in row.items():
        ref = original[i][bone]
        if 60 <= i < 180 and bone in names:
            x, y, z, w = preview["frames"][i - 60]["rotations"][names[bone]]
            expected = Quaternion((w, x, y, z))
            max_angle = max(max_angle, angle(expected, mat.to_quaternion()))
        elif bone in names:
            max_outside = max(
                max_outside, angle(ref.to_quaternion(), mat.to_quaternion())
            )
        if bone in names:
            assert (mat.to_scale() - ref.to_scale()).length < 1e-5
            assert (mat.translation - ref.translation).length < 1e-5
        else:
            max_pose = max(
                max_pose,
                max(abs(a - b) for r, s in zip(mat, ref) for a, b in zip(r, s)),
            )
print(
    "T10 unselected matrix deviation",
    max_pose,
    "outside angle (deg)",
    max_outside,
    "preview error (deg)",
    max_angle,
)
assert max_pose < 1e-6 and max_angle < 0.01 and max_outside < 0.01
