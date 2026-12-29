"""Put real key poses with Bezier handles into a .blend and photograph every key.

Run with Blender --background file.blend --python-exit-code 1 --python blender_keys.py -- spec.json
spec: {"tracks": [{"bones": [[name, path]], "keys": [frame], "curves": [per gap: null | [per bone: [x1,y1,x2,y2]]], "labels": [...]}],
"camera": {"right", "up"} (glTF world), "hand": [wrist bone, middle knuckle bone], "guide": text, "pictures": folder|null,
"final": GLB with inertia | null}
The .blend was baked from the same keys, so their values are read off its own curves. Only the
"_edit" action changes; "_baked" keeps every frame. Inertia and elasticity come as an NLA strip under the
keys: the active action is combined with it, so the keys stay the only thing to edit and the strip's
influence is the amount of elasticity.
"""

import json
import math
import sys

import bpy
from mathutils import Matrix, Quaternion, Vector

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


def curves_of(owner, act):
    if hasattr(act, "fcurves"):
        return act.fcurves
    slot = owner.animation_data.action_slot
    return [c for layer in act.layers for strip in layer.strips for bag in [strip.channelbag(slot)] if bag for c in bag.fcurves]


def rotations(owner, act, frames):
    """{data path: [quaternion per frame]} of the bones."""
    found = {}
    for c in curves_of(owner, act):
        if c.data_path.endswith("rotation_quaternion"):
            found.setdefault(c.data_path, [None] * 4)[c.array_index] = c
    return {p: [Quaternion([c.evaluate(f) for c in g]).normalized() for f in frames] for p, g in found.items() if all(g)}


groups = {}
for curve in curves:
    groups.setdefault(curve.data_path, []).append(curve)

written = 0
for track in spec["tracks"]:
    for channel, (bone, path) in enumerate(track["bones"]):
        kind = {"rotation": "rotation_quaternion", "translation": "location"}.get(path)
        group = sorted(groups.get(f'pose.bones["{bone}"].{kind}', []), key=lambda c: c.array_index)
        if not group:
            raise SystemExit(f"No curves for {bone} {path}")
        poses = [[c.evaluate(f) for c in group] for f in track["keys"]]
        if path == "rotation":
            for i in range(1, len(poses)):
                if sum(a * b for a, b in zip(poses[i], poses[i - 1])) < 0:
                    poses[i] = [-v for v in poses[i]]
        for c, curve in enumerate(group):
            points = curve.keyframe_points
            points.clear()
            points.add(len(poses))
            for i, frame in enumerate(track["keys"]):
                points[i].co = frame, poses[i][c]
                points[i].interpolation = "BEZIER"
                points[i].handle_left_type = points[i].handle_right_type = "FREE"
                points[i].handle_left = frame - 1, poses[i][c]
                points[i].handle_right = frame + 1, poses[i][c]
            for i, shape in enumerate(track["curves"]):
                (fa, va), (fb, vb) = (track["keys"][i], poses[i][c]), (track["keys"][i + 1], poses[i + 1][c])
                x1, y1, x2, y2 = shape[channel] if shape else (1 / 3, 0, 2 / 3, 1)
                points[i].handle_right = fa + (fb - fa) * x1, va + (vb - va) * y1
                points[i + 1].handle_left = fa + (fb - fa) * x2, va + (vb - va) * y2
            written += len(poses)

if spec["final"]:
    first, last = round(action.frame_range[0]), round(action.frame_range[1])
    frames = list(range(first, last + 1))
    plain = rotations(armature, action, frames)
    old = {k: set(getattr(bpy.data, k)) for k in ("objects", "actions", "meshes", "armatures", "materials", "images", "collections")}
    bpy.ops.import_scene.gltf(filepath=spec["final"], guess_original_bind_pose=False)
    other = next(o for o in set(bpy.data.objects) - old["objects"] if o.type == "ARMATURE")
    final = rotations(other, other.animation_data.action, frames)
    for kind in old:
        store = getattr(bpy.data, kind)
        for item in set(store) - old[kind]:
            store.remove(item)
    data = armature.animation_data
    data.action = None
    spring = bpy.data.actions.new(action.name.replace("_edit", "_spring"))
    data.action = spring
    for path, quats in final.items():
        if path not in plain:
            continue
        name = path.split('"')[1]
        bone = armature.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        deltas = [f @ p.inverted() for f, p in zip(quats, plain[path])]
        if max(2 * math.acos(min(1.0, abs(d.w))) for d in deltas) < 1e-4:
            continue
        bone.rotation_quaternion = (1, 0, 0, 0)
        bone.keyframe_insert("rotation_quaternion", frame=first)
        for c in curves_of(armature, spring):
            if c.data_path == path:
                c.keyframe_points.clear()
                c.keyframe_points.add(len(frames))
                c.keyframe_points.foreach_set("co", [v for f, d in zip(frames, deltas) for v in (f, (d if d.w >= 0 else -d)[c.array_index])])
                for point in c.keyframe_points:
                    point.interpolation = "LINEAR"
                c.update()
    slot = data.action_slot if hasattr(data, "action_slot") else None
    data.action = None
    strip = data.nla_tracks.new()
    strip.name = "Elasticity"
    strip = strip.strips.new("Elasticity", first, spring)
    if slot and hasattr(strip, "action_slot"):
        strip.action_slot = slot
    strip.blend_type, strip.extrapolation = "REPLACE", "HOLD"
    data.action = action
    if getattr(action, "slots", None):
        data.action_slot = action.slots[0]
    data.action_blend_type = "COMBINE"

scene.timeline_markers.clear()
main = spec["tracks"][0]
for k, (frame, label) in enumerate(zip(main["keys"], main["labels"])):
    scene.timeline_markers.new(f"{k}: {label}", frame=frame)
text = bpy.data.texts.get("KEYPOSES") or bpy.data.texts.new("KEYPOSES")
text.clear()
text.write(spec["guide"])
scene.frame_set(0)
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_mainfile(compress=True)
print(f"KEYS {written}")

if spec["pictures"]:
    camera = bpy.data.objects.new("look", bpy.data.cameras.new("look"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type, camera.data.ortho_scale, camera.data.clip_start = "ORTHO", 0.27, 0.001
    armature.show_in_front = False
    armature.hide_render = True
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = 320
    scene.display.shading.light = "STUDIO"
    scene.display.shading.show_cavity = True
    right, up = (Vector((x, -z, y)) for x, y, z in (spec["camera"]["right"], spec["camera"]["up"]))
    back = right.cross(up)
    for k, frame in enumerate(main["keys"]):
        scene.frame_set(frame)
        wrist, knuckle = (armature.matrix_world @ armature.pose.bones[n].head for n in spec["hand"])
        turn = Matrix((right, up, back)).transposed().to_4x4()
        turn.translation = knuckle + (knuckle - wrist) * 0.15 + back * 0.6
        camera.matrix_world = turn
        # The body may stand between this camera and the hand.
        camera.data.clip_start = 0.6 - 0.16
        scene.render.filepath = f'{spec["pictures"]}/{k:03d}.png'
        bpy.ops.render.render(write_still=True)
