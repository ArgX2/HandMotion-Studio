"""Write an animated GLB as FBX, or as a .blend file that opens ready to edit.

Run with Blender --background --factory-startup --python-exit-code 1 --python blender_fbx.py -- in.glb out.fbx fps [preset]
preset "blend": save a Blender file instead of FBX.
preset "default": Y up, -Z forward (glTF like). "ue5": Z up, -Y forward, as Unreal Engine 5 expects.
Both write the FBX unit scale so the size stays correct in the target program.
"""

import sys

import bpy

args = sys.argv[sys.argv.index("--") + 1 :]
source, target, fps = args[:3]
preset = args[3] if len(args) > 3 else "default"
name = args[4] if len(args) > 4 else "HandMotion"
bpy.ops.wm.read_factory_settings(use_empty=True)  # no default cube, light or camera
bpy.context.scene.render.fps = int(fps)
# Bones follow the node transforms. Guessing the bind pose from inverse bind matrices moves
# bones of rigs whose matrices for unweighted joints are placeholders.
bpy.ops.import_scene.gltf(filepath=source, guess_original_bind_pose=False)

scene = bpy.context.scene
scene.name = "HandMotion"  # becomes the FBX take name: "<armature>|HandMotion"

# The glTF importer adds an "Icosphere" mesh to draw bones with. It is not part of the
# character and would otherwise be written into the file as a 2 m ball.
armatures = [o for o in scene.objects if o.type == "ARMATURE"]
shapes = {p.custom_shape for a in armatures for p in a.pose.bones if p.custom_shape}
for a in armatures:
    for p in a.pose.bones:
        p.custom_shape = None
for shape in shapes:
    mesh = shape.data
    bpy.data.objects.remove(shape, do_unlink=True)
    if mesh and not mesh.users:
        bpy.data.meshes.remove(mesh)
for collection in list(bpy.data.collections):
    if not collection.all_objects:
        bpy.data.collections.remove(collection)

action = next((a for a in bpy.data.actions), None)
if action:
    first, last = action.frame_range
    scene.frame_start, scene.frame_end = round(first), round(last)
    scene.frame_set(scene.frame_start)

if preset == "blend":
    for a in armatures:
        a.show_in_front = True  # bones stay clickable through the mesh
    if action:
        # The export as baked stays untouched; editing happens on a copy of it.
        action.name = name + "_baked"
        action.use_fake_user = True
        for a in armatures:
            data = a.animation_data
            if data and data.action == action:
                slot = data.action_slot.identifier if getattr(data, "action_slot", None) else None
                edit = action.copy()
                edit.name = name + "_edit"
                data.action = edit
                if slot:
                    data.action_slot = edit.slots[slot]
    bpy.ops.file.pack_all()  # textures travel inside the file
    bpy.ops.wm.save_as_mainfile(filepath=target, compress=True)
    sys.exit(0)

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
