"""Find finger snaps in a saved project or a video and export them rebuilt.

    .venv\\Scripts\\python.exe -m tools.snap --project auto-xxxx
    .venv\\Scripts\\python.exe -m tools.snap --video C:\\clip.mp4 --side Left --detect-only

Writes <name>_snap.glb, .blend (thinned finger keys, phase markers), _ue5.fbx and .json to
.data/exports. The project itself is not changed. Uncertain snaps are only listed; --all uses them.
"""

import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent import project  # noqa: E402
from src.agent.client import DATA, ApiError  # noqa: E402
from src.agent.session import Session  # noqa: E402
from src.export import fbxio  # noqa: E402
from src.core import rig as rigmod  # noqa: E402
from src.refine import snap_detect, snap_refine  # noqa: E402


def thin_keys(blend, spec):
    """(kept, total) finger keys after the _edit action of a .blend was made editable."""
    with tempfile.TemporaryDirectory(dir=DATA) as folder:
        path = Path(folder, "spec.json")
        path.write_text(json.dumps(spec), "utf8")
        script = Path(snap_refine.__file__).with_name("blender_snap.py")
        done = subprocess.run(
            [fbxio.find_blender(), "--background", str(blend), "--python-exit-code", "1", "--python", str(script), "--", str(path)],
            capture_output=True, text=True, encoding="utf8", errors="replace", timeout=180,
        )
    line = next((x for x in done.stdout.splitlines() if x.startswith("KEYS ")), None)
    if done.returncode or not line:
        raise RuntimeError("Blender could not thin the keys:\n" + (done.stdout + done.stderr)[-1500:])
    total, kept = map(int, line.split()[1:])
    return kept, total


def main():
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = ask.add_mutually_exclusive_group(required=True)
    source.add_argument("--project")
    source.add_argument("--video")
    ask.add_argument("--side", choices=["Left", "Right"])
    ask.add_argument("--detect-only", action="store_true")
    ask.add_argument("--all", action="store_true", help="also rebuild snaps marked uncertain")
    ask.add_argument("--snap-frames", type=int, default=2, help="output frames from release to palm (default 2)")
    ask.add_argument("--rebound", type=float, default=6.0, help="degrees of spring-back in the palm")
    ask.add_argument("--turn", type=float, default=45.0, help="degrees the forearm turns to show the thumb side")
    ask.add_argument("--faithful", action="store_true", help="stay with the tracked poses, wrist and arm")
    ask.add_argument("--name", help="output file name")
    ask.add_argument("--overwrite", action="store_true")
    args = ask.parse_args()

    session = Session()
    print((session.open_project(args.project) if args.project else session.open_video(args.video, side=args.side)).splitlines()[0])
    state = session.state
    s = state["settings"]
    if s["both"] or s["swaps"] or s["mirror"] == "on":
        raise ApiError("This prototype handles one hand without label swaps or mirroring")
    side = args.side or s["side"]
    if side != s["side"]:
        raise ApiError(f"The project animates the {s['side']} hand")
    times = session.meta["times"][s["start"] : s["end"] + 1]
    frames = session.api.get(f"/raw/{state['video']}", start=s["start"], end=s["end"], backend=s["backend"])["frames"]
    video = DATA / Path(session.meta["url"]).name
    snaps = snap_detect.detect(frames, times, video, sides=(side,))
    for x in snaps:
        sound = "-" if x.audio is None else f"{x.audio:.2f}"
        print(f"{'snap     ' if x.auto else 'uncertain'} {times[x.land]:.3f}s  source frames: contact {x.contact + s['start']}, release {x.release + s['start']}, land {x.land + s['start']}  confidence {x.confidence:.2f} (pose {x.pose:.2f}, sound {sound}, picture {x.motion or 0:.2f})")
    use = [x for x in snaps if x.auto or args.all]
    if not use:
        print("No certain snap found.")
    if args.detect_only or not use:
        return

    name = args.name or f"{args.project or Path(args.video).stem}_snap"
    folder = DATA / "exports"
    targets = {k: folder / f"{name}{v}" for k, v in {"glb": ".glb", "blend": ".blend", "ue5": "_ue5.fbx", "json": ".json"}.items()}
    if not args.overwrite and (old := [str(p) for p in targets.values() if p.exists()]):
        raise ApiError("Already there (use --name or --overwrite): " + ", ".join(old))
    mapping = session.solve()["mapping"]
    glb = session.api.request("POST", "/glb", json=project.clip(state)).content
    points = snap_detect.hand_track(frames, side)
    options = snap_refine.Options(snap_frames=args.snap_frames, rebound=args.rebound, turn=args.turn, perform=not args.faithful)
    reports = []
    for x in use:
        glb, report = snap_refine.refine(glb, mapping, side, x, points, times, options)
        reports.append({"detected": x.to_json(), **report})
    folder.mkdir(parents=True, exist_ok=True)
    targets["glb"].write_bytes(glb)
    fps = round(reports[0]["fps"])
    with ThreadPoolExecutor(2) as pool:  # two independent Blender runs
        for kind, data in zip(("blend", "ue5"), pool.map(lambda kind: fbxio.write_fbx(glb, DATA, fps, kind), ("blend", "ue5"))):
            targets[kind].write_bytes(data)
    nodes = rigmod.unpack(glb)[0]["nodes"]
    ranges = []
    for r in reports:
        n = r["samples"]
        marks = {k: n[k] for k in ("contact", "release", "land", "settle")}
        ranges.append({"first": n["first"], "last": n["last"], "keep": sorted(marks.values()), "marks": marks})
    kept, total = thin_keys(targets["blend"], {"bones": [nodes[mapping[r]]["name"] for r in snap_refine.ROLES], "ranges": ranges, "error": 1.0})
    targets["json"].write_text(json.dumps({"snaps": reports, "finger_keys": {"baked": total, "edit": kept}}, indent=1), "utf8")
    for r in reports:
        print("before", r["before"])
        print("after ", r["after"])
    print(f"finger keys in the rebuilt part: {total} -> {kept}")
    for path in targets.values():
        print(path)


if __name__ == "__main__":
    try:
        main()
    except (ApiError, ValueError, RuntimeError) as e:
        raise SystemExit(f"error: {e}")
