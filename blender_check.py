"""Run with Blender --background --factory-startup --python-exit-code 1 --python blender_check.py -- sample.glb"""

import sys
from math import degrees

import bpy

scene = bpy.context.scene
scene.render.fps = 60
bpy.ops.import_scene.gltf(filepath=sys.argv[-1])
arm = next(o for o in scene.objects if o.type == "ARMATURE")
assert arm.data.bones["index_02_r"].parent.name == "index_01_r"
assert arm.data.bones["index_03_r"].parent.name == "index_02_r"
action = arm.animation_data.action
a, b = action.frame_range
assert abs(b - a - 120) < 0.01, (a, b)
scene.frame_set(int(a) + 30)
for i in range(1, 4):
    bone = arm.pose.bones[f"index_0{i}_r"]
    q = bone.matrix_basis.to_quaternion()
    print(bone.name, q)
    assert abs(degrees(q.angle) - 30) < 0.1
    assert q.x > 0
assert arm.pose.bones["middle_01_r"].matrix_basis.to_quaternion().angle < 0.001
print("Blender synthetic import OK", a, b)
