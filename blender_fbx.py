"""Write an animated GLB as FBX.

Run with Blender --background --factory-startup --python-exit-code 1 --python blender_fbx.py -- in.glb out.fbx fps [preset]
preset "default": Y up, -Z forward (glTF like). "ue5": Z up, -Y forward, as Unreal Engine 5 expects.
Both write the FBX unit scale so the size stays correct in the target program.
"""

import sys

import bpy

args = sys.argv[sys.argv.index("--") + 1 :]
source, target, fps = args[:3]
preset = args[3] if len(args) > 3 else "default"
bpy.ops.wm.read_factory_settings(use_empty=True)  # no default cube, light or camera
bpy.context.scene.render.fps = int(fps)
# Bones follow the node transforms. Guessing the bind pose from inverse bind matrices moves
# bones of rigs whose matrices for unweighted joints are placeholders.
bpy.ops.import_scene.gltf(filepath=source, guess_original_bind_pose=False)
action = next((a for a in bpy.data.actions), None)
if action:
    first, last = action.frame_range
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = int(first), int(last)
axes = (
    {"axis_forward": "-Y", "axis_up": "Z"}
    if preset == "ue5"
    else {"axis_forward": "-Z", "axis_up": "Y"}
)
bpy.ops.export_scene.fbx(
    filepath=target,
    use_selection=False,
    add_leaf_bones=False,
    bake_anim=bool(action),
    bake_anim_use_all_actions=False,
    bake_anim_use_nla_strips=False,
    bake_anim_simplify_factor=0.0,
    bake_anim_force_startend_keying=True,
    object_types={"ARMATURE", "MESH"},
    apply_scale_options="FBX_SCALE_UNITS",
    primary_bone_axis="Y",
    secondary_bone_axis="X",
    **axes,
)
