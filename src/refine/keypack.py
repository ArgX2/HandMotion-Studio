"""A folder with a motion as key poses, ready for a person or any AI to edit.

keyposes.json   the source of truth (see keymotion)
motion.blend    the "_edit" action holds only the key poses, with Bezier handles between them;
                inertia and elasticity lie under it as an NLA strip
motion.glb, motion_ue5.fbx   the same motion baked to every frame
keyposes.png    the character at every key; keyposes_video.png adds the filmed frame above it
AI_GUIDE.md     how to read and change all this
"""

import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw

from src.agent import project
from src.agent.client import DATA, ApiError
from src.arm import camera
from src.core import rig as rigmod
from src.export import fbxio

from src.refine import keyposes
from src.refine.keymotion import EASES, KeyMotion

CELL = 300

GUIDE = """# Editing this motion

The motion was filmed, tracked and reduced to key poses. Between two keys every joint goes straight
from one pose to the next; a Bezier curve (x1,y1,x2,y2 as in CSS) sets the speed. "hold" keeps a pose.
Fingers, wrist and arm have independent keys on one clock ({fps:.0f} frames per second). A wrist snap
has a key at its start and one where its braking ends; keep that pair, it is what makes the hand alive.

Work in this order:
1. Look at keyposes_video.png (filmed frame above, character below) and the table underneath.
2. Fix wrong poses first. The camera sees no depth, so tracking reads a straight finger as 30-45 %
   closed and guesses hidden fingers. Trust the filmed frame, not the number.
3. Delete keys that are only on the way from one pose to the next, or that show a tracking error.
4. Then shape the timing. "filmed" measures how each finger really sped up and slowed down and is the
   best start; "snap" and "accelerate" suit strikes, "arrive" reaching a pose, "soft" the rest.
   Inertia is added afterwards from the speed itself: late starts, overshoot and settling. Do not key
   those by hand; set their amount with feel.
5. Read the check, look at the new pictures, and repeat.

Change it with commands, not by writing quaternions:

    .venv\\Scripts\\python.exe -m tools.keyposes edit {name} "[{{\\"op\\":\\"bend\\",\\"key\\":0,\\"finger\\":\\"index\\",\\"percent\\":5}}]"
    .venv\\Scripts\\python.exe -m tools.keyposes edit {name} changes.json --as {name}_v2

or the MCP tools keyposes_show and keyposes_edit. Changes run in order; keys are renumbered after add/delete.

| op | fields |
|---|---|
| bend | key, finger, percent (0 straight .. 100 closed) or degrees [knuckle, middle, tip] (thumb: 2 numbers) |
| turn | key, bone, degrees [x, y, z] about the bone's own axes (track "wrist" for the wrist, "arm" for the arm) |
| track | key, finger (or none for the whole pose): back to what the tracking saw at that moment |
| copy | key, from: take over the whole pose of another key |
| move | key, seconds |
| ease | key (or "all"), curve: filmed, {eases}, hold, or [x1, y1, x2, y2] - from this key to the next |
| delete / add | key / seconds |
| feel | elastic (fingers) and/or snap (counter-move, overshoot and settling of the wrist) and/or flow (the small filmed movement laid on the keys, so holds stay alive) and/or tension (muscles and tendons: bracing before a move, squeezing into a pose, fingers dragging their neighbours, wrist and fingers pulling on each other): 0 none, 1 natural, 2 strong |

All take "track": "fingers" (default), "wrist" or "arm". Editing motion.blend by hand works too, but the next
command rebuilds it from keyposes.json.

# Current keys

```
{table}
```

# Check

{check}
"""


def folder(name):
    if not name or not all(c.isalnum() or c in "-_" for c in name):
        raise ApiError("A name has letters, digits, _ and - only")
    return DATA / "keyposes" / name


def make(session, name, options=None, overwrite=False):
    """Reduce the open project to key poses and write its folder."""
    state = session.need()
    s = state["settings"]
    if (folder(name) / "keyposes.json").exists() and not overwrite:
        raise ApiError(f"Key poses '{name}' exist already. Use another name, or overwrite if the edits in them may go.")
    if s["both"] or s["composite"]:
        raise ApiError("Key poses work on one hand at a time: turn off both hands and compositing")
    glb = session.api.request("POST", "/glb", json=project.clip(state)).content
    solved = session.solve()
    motion, source = start(name, glb, solved["mapping"], s["side"], session.meta, s["start"], s["end"], s["view"], options)
    return write(name, motion, source)


def start(name, glb, mapping, side, meta, first, last, view, options=None):
    """Extract the key poses and store them, without the files that need Blender."""
    motion = KeyMotion(glb, mapping, side).extract(options)
    target = folder(name)
    target.mkdir(parents=True, exist_ok=True)
    (target / "tracked.glb").write_bytes(glb)
    times = meta["times"][first : last + 1]
    source = {"video": Path(meta["url"]).name, "start": first, "times": [t - times[0] for t in times], "view": view}
    store(name, motion, source)
    return motion, source


def store(name, motion, source):
    path = folder(name) / "keyposes.json"
    fresh = path.with_suffix(".tmp")
    fresh.write_text(json.dumps({**motion.to_json(), "source": source}, indent=1), "utf8")
    fresh.replace(path)


def read(name):
    target = folder(name)
    if not (target / "keyposes.json").exists():
        have = sorted(p.parent.name for p in (DATA / "keyposes").glob("*/keyposes.json"))
        raise ApiError(f"No key poses named '{name}'. There are: " + (", ".join(have) or "none"))
    data = json.loads((target / "keyposes.json").read_text("utf8"))
    return KeyMotion((target / "tracked.glb").read_bytes(), data["mapping"], data["side"]).load(data), data["source"]


def edit(name, changes, save_as=None):
    """Apply changes and write everything again, under another name when `save_as` is given."""
    motion, source = read(name)
    motion.edit(changes)
    if save_as:
        target = folder(save_as)
        if (target / "keyposes.json").exists():
            raise ApiError(f"Key poses '{save_as}' exist already")
        target.mkdir(parents=True, exist_ok=True)
        (target / "tracked.glb").write_bytes((folder(name) / "tracked.glb").read_bytes())
    return write(save_as or name, motion, source)


def summary(name, motion):
    found = motion.check()
    lines = [motion.table(), "", "difference from the tracking (deg): " + json.dumps(found["difference_from_tracking_deg"])]
    if found["wrist_snaps"]:
        lines.append("wrist snaps (speed_kept 0.85..1.1 and late_frames within 1 are good; edits may change them on purpose):")
        lines += [f"- frame {s['frame']}: {s['degrees']} deg, speed_kept {s['speed_kept']}, late_frames {s['late_frames']}" for s in found["wrist_snaps"]]
    lines += ["problems:"] + [f"- {p}" for p in found["problems"]] if found["problems"] else ["no problems found"]
    return "\n".join([*lines, f"folder: {folder(name)}"])


def write(name, motion, source):
    """Write every file of the folder from the keys. Returns the text summary."""
    target = folder(name)
    glb = motion.glb()
    fps = round(motion.fps)
    text = summary(name, motion)
    table, _, check = text.partition("\n\n")
    guide = GUIDE.format(fps=motion.fps, name=name, eases=", ".join(EASES), table=table, check=check)
    with tempfile.TemporaryDirectory(dir=DATA) as work:
        work = Path(work)
        with ThreadPoolExecutor(2) as pool:  # two independent Blender runs
            ue5 = pool.submit(fbxio.write_fbx, glb, DATA, fps, "ue5")
            blend = pool.submit(keyed_blend, work, motion.glb(0), fps, motion, source, guide)
            fbx, blend = ue5.result(), blend.result()
        pictures = [Image.open(p).convert("RGB") for p in sorted(work.glob("*.png"))]
        plain, filmed = sheets(motion, source, pictures)
        plain.save(target / "keyposes.png")
        if filmed:
            filmed.save(target / "keyposes_video.png")
    (target / "motion.blend").write_bytes(blend)
    (target / "motion_ue5.fbx").write_bytes(fbx)
    (target / "motion.glb").write_bytes(glb)
    (target / "AI_GUIDE.md").write_text(guide, "utf8")
    store(name, motion, source)  # last: the rest is complete
    return text


def keyed_blend(work, glb, fps, motion, source, guide):
    path = work / "motion.blend"
    (work / "final.glb").write_bytes(motion.glb())
    path.write_bytes(fbxio.write_fbx(glb, DATA, fps, "blend", name=motion.side + "Hand"))
    doc = rigmod.unpack(glb)[0]
    axes = camera.body_axes(rigmod.Rig(doc), motion.mapping, motion.side)[0]
    view = camera.camera_to_rig(axes, source["view"], 0, 0).T
    fingers = motion.tracks["fingers"]
    spec = {
        "tracks": [
            {"bones": [[motion.names[node], p] for node, p in t.nodes], "keys": [int(k) for k in t.keys], "curves": [None if c is None else [keyposes.curve_of(c, p) for p in t.parts] for c in t.curves],
             "labels": [motion.describe(k)["label"] for k in range(len(t.keys))] if t is fingers else []}
            for t in (fingers, *(t for t in motion.tracks.values() if t is not fingers))
        ],
        "camera": {"right": view[0].tolist(), "up": view[1].tolist()},
        "hand": [motion.names[motion.mapping["wrist"]], motion.names[motion.mapping["middle1"]]],
        "guide": guide,
        "pictures": str(work),
        "final": str(work / "final.glb") if motion.elastic > 0 or motion.snap > 0 or motion.flow > 0 or motion.tension > 0 else None,
    }
    (work / "spec.json").write_text(json.dumps(spec), "utf8")
    done = subprocess.run(
        [fbxio.find_blender(), "--background", str(path), "--python-exit-code", "1", "--python", str(Path(__file__).with_name("blender_keys.py")), "--", str(work / "spec.json")],
        capture_output=True, text=True, encoding="utf8", errors="replace", timeout=300,
    )
    if done.returncode or "KEYS " not in done.stdout:
        raise RuntimeError("Blender could not write the key poses:\n" + (done.stdout + done.stderr)[-1500:])
    return path.read_bytes()


def filmed_frames(motion, source):
    """The video around the hand at every finger key, or None when the video is gone."""
    path = DATA / source["video"]
    if not path.is_file():
        return None
    times = np.array(source["times"])
    want = [source["start"] + int(np.abs(times - motion.times[k]).argmin()) for k in motion.tracks["fingers"].keys]
    out = {}
    with av.open(str(path)) as video:
        video.streams.video[0].codec_context.thread_type = "AUTO"
        for i, frame in enumerate(video.decode(video=0)):
            if i in want:
                image = frame.to_image()
                image.thumbnail((CELL * 2, CELL * 2))
                out[i] = image
            if i >= max(want):
                break
    return [out[i] for i in want] if all(i in out for i in want) else None


def sheets(motion, source, pictures):
    """(character at every key, the same with the filmed frames above or None)."""
    fingers = motion.tracks["fingers"]
    filmed = filmed_frames(motion, source)
    columns = 6
    rows = -(-len(pictures) // columns)

    def draw(film):
        tall = CELL + 44 + (CELL * 9 // 16 if film else 0)
        sheet = Image.new("RGB", (columns * CELL, rows * tall), "#15181d")
        pen = ImageDraw.Draw(sheet)
        for k, picture in enumerate(pictures):
            x, y = k % columns * CELL, k // columns * tall
            then = "" if k == len(pictures) - 1 else "   = hold" if fingers.curves[k] is None else ""
            pen.text((x + 6, y + 2), f"key {k}   {motion.times[fingers.keys[k]]:.2f}s{then}", fill="#ffd93d", font_size=18)
            pen.text((x + 6, y + 23), motion.describe(k)["label"], fill="#c8c8c8", font_size=14)
            y += 44
            if film:
                image = film[k].resize((CELL - 4, CELL * 9 // 16 - 4))
                sheet.paste(image, (x, y))
                y += CELL * 9 // 16
            sheet.paste(picture.resize((CELL - 4, CELL - 4)), (x, y))
        return sheet

    return draw(None), draw(filmed) if filmed else None
