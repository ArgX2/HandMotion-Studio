"""What Blender finds in the exported files. Skipped on machines without Blender."""

import json
import subprocess

import pytest

from src.export import fbxio
from src.core import motion

blender = fbxio.find_blender()
pytestmark = pytest.mark.skipif(not blender, reason="Blender is not installed")

PROBE = """
import bpy, json, sys
path, out = sys.argv[-2:]
if path.endswith(".blend"):
    bpy.ops.wm.open_mainfile(filepath=path)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=path)
scene = bpy.context.scene
json.dump({
    "meshes": [o.name for o in scene.objects if o.type == "MESH"],
    "actions": sorted(a.name for a in bpy.data.actions),
    "active": [o.animation_data.action.name for o in scene.objects if o.type == "ARMATURE" and o.animation_data and o.animation_data.action],
    "fps": scene.render.fps,
    "range": [scene.frame_start, scene.frame_end],
}, open(out, "w"))
"""


def probe(tmp_path, data, suffix):
    source, script, out = tmp_path / ("in" + suffix), tmp_path / "probe.py", tmp_path / "out.json"
    source.write_bytes(data)
    script.write_text(PROBE, encoding="utf8")
    subprocess.run(
        [blender, "--background", "--factory-startup", "--python-exit-code", "1",
         "--python", str(script), "--", str(source), str(out)],
        check=True, capture_output=True, timeout=180,
    )
    return json.loads(out.read_text())


@pytest.mark.parametrize("preset,suffix", [("default", ".fbx"), ("blend", ".blend")])
def test_exported_file_holds_only_the_rig_and_one_named_animation(tmp_path, preset, suffix):
    # 31 samples at 30 fps: one second of one turning bone.
    result = {
        "duration": 1.0, "fps": 30, "count": 31,
        "settings": {"selected": ["wrist"]},
        "frames": [{"time": i / 30, "rotations": {"wrist": [0, 0, 0, 1]}} for i in range(31)],
    }
    from src.core import rig
    from src.core import validate

    doc, blob, _ = validate.require_valid(motion.standard_glb())
    mapping = rig.Rig(doc).auto("Right")
    glb = motion.animate(doc, blob, mapping, result)
    seen = probe(tmp_path, fbxio.write_fbx(glb, tmp_path, 30, preset), suffix)
    assert not [m for m in seen["meshes"] if "Icosphere" in m]
    if preset == "default":
        assert len(seen["actions"]) == 1 and "HandMotion" in seen["actions"][0]
    else:  # the FBX importer does not restore these
        assert seen["actions"] == ["HandMotion_baked", "HandMotion_edit"]
        assert seen["active"] == ["HandMotion_edit"]
        assert seen["fps"] == 30
        assert seen["range"] == [0, 30]
