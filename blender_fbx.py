"""Run with Blender --background --factory-startup --python-exit-code 1 --python blender_fbx.py -- in.glb out.fbx fps"""

import sys

import bpy

source, target, fps = sys.argv[-3:]
bpy.context.scene.render.fps = int(fps)
bpy.ops.import_scene.gltf(filepath=source)
action = next((a for a in bpy.data.actions), None)
if action:
    first, last = action.frame_range
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = int(first), int(last)
bpy.ops.export_scene.fbx(
    filepath=target,
    use_selection=False,
    add_leaf_bones=False,
    bake_anim=True,
    bake_anim_use_all_actions=False,
    bake_anim_use_nla_strips=False,
    bake_anim_simplify_factor=0.0,
    object_types={"ARMATURE", "MESH"},
    axis_forward="-Z",
    axis_up="Y",
    apply_scale_options="FBX_SCALE_UNITS",
)
