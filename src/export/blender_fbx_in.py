"""Read an FBX rig with Blender and write it as GLB.

Run with Blender --background --factory-startup --python-exit-code 1 --python blender_fbx_in.py -- in.fbx out.glb summary.json
The bone hierarchy and names are kept so the GLB goes through the same mapping flow.
"""

import json
import sys

import bpy

source, target, summary = sys.argv[-3:]


def fail(code, text):
    with open(summary, "w", encoding="utf8") as f:
        json.dump({"ok": False, "code": code, "message": text}, f)
    sys.exit(3)


bpy.ops.wm.read_factory_settings(use_empty=True)  # no default cube, light or camera
try:
    bpy.ops.import_scene.fbx(filepath=source)
except Exception as e:  # noqa: BLE001
    fail("read", str(e)[:200])
armatures = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
if not armatures:
    fail("no_armature", "no armature in file")
bones = sum(len(a.data.bones) for a in armatures)
if not bones:
    fail("no_bones", "armature has no bones")
actions = len(bpy.data.actions)
try:
    bpy.ops.export_scene.gltf(
        filepath=target,
        export_format="GLB",
        export_animations=True,
        export_skins=True,
        export_yup=True,
        export_apply=False,
    )
except Exception as e:  # noqa: BLE001
    fail("write", str(e)[:200])
with open(summary, "w", encoding="utf8") as f:
    json.dump(
        {
            "ok": True,
            "armatures": len(armatures),
            "bones": bones,
            "actions": actions,
            "meshes": sum(o.type == "MESH" for o in bpy.context.scene.objects),
        },
        f,
    )
