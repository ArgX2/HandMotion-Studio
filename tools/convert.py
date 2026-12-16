"""Local batch entry point using the same cache and clip schema as FastAPI."""

import argparse
import time
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile

from src.api import server as s


def overlay(clip, rows, path):
    import av
    from PIL import ImageDraw

    meta = clip.meta()
    src = s.DATA / Path(meta["url"]).name
    with (
        av.open(
            str(src), format="mov", options={"protocol_whitelist": "file"}
        ) as video,
        av.open(str(path), "w") as out,
    ):
        stream = out.add_stream("mpeg4", rate=round(meta["fps"]))
        stream.cctx.width = meta["width"]
        stream.cctx.height = meta["height"]
        stream.cctx.time_base = Fraction(1, 60000)
        for i, frame in enumerate(video.decode(video=0)):
            if i < clip.start:
                continue
            if i > clip.end:
                break
            row = rows[i - clip.start]
            image = frame.to_image()
            pen = ImageDraw.Draw(image)
            for hand in row["hands"]:
                color = "#00ffd4" if hand["side"] == "Right" else "#ffa745"
                points = [
                    (x * image.width, y * image.height) for x, y, _ in hand["image"]
                ]
                for base in range(1, 21, 4):
                    pen.line([points[0], *points[base : base + 4]], fill=color, width=3)
                for x, y in points:
                    pen.ellipse(
                        (x - 4, y - 4, x + 4, y + 4), fill=color, outline="black"
                    )
            pen.text(
                (8, 8),
                str(i)
                + " "
                + (", ".join(h["side"] for h in row["hands"]) or "Missing"),
                stroke_width=2,
                stroke_fill="black",
            )
            target = av.VideoFrame.from_image(image)
            target.pts = round((row["time"] - rows[0]["time"]) * 60000)
            target.time_base = Fraction(1, 60000)
            out.mux(stream.encode(target))
        out.mux(stream.encode())


def upload(path, endpoint):
    with path.open("rb") as stream:
        return endpoint(UploadFile(stream, filename=path.name))


def convert(args):
    if args.project:
        clip = s.Clip.model_validate_json(args.project.read_bytes())
    else:
        meta = upload(args.video, s.upload_video)
        rig = upload(args.rig, s.upload_rig)["id"] if args.rig else "standard"
        clip = s.Clip(
            video=meta["id"],
            start=args.start,
            end=len(meta["times"]) - 1 if args.end is None else args.end,
            side=args.side,
            rig=rig,
            reference=args.reference,
            fps=args.fps,
            gap=args.gap,
            composite={
                "animation": args.animation,
                "insert": args.insert,
                "weight": args.weight,
                "fadeIn": args.fade_in,
                "fadeOut": args.fade_out,
            }
            if args.animation is not None
            else None,
        )
        clip.mapping = s.remap(s.Mapping(rig=rig, side=clip.side))["mapping"]
    info = s.track(clip)
    try:
        while info["status"] == "running":
            print(
                f"Tracking {info['done']}/{info['total']} (cached {info['cached']})",
                end="\r",
                flush=True,
            )
            time.sleep(0.2)
            info = s.job(info["id"])
    except KeyboardInterrupt:
        s.cancel_job(info["id"])
        raise
    if info["status"] != "complete":
        raise ValueError(info.get("error", info["status"]))
    key = uuid4().hex
    folder = s.DATA / "exports" / key
    print("Output", folder)
    state = clip.model_dump()
    s.put_project(key, state)
    s.save(folder / "clip.json", state)
    raw = s.raw(clip.video, clip.start, clip.end)
    s.save(folder / "raw.json", raw)
    if args.overlay:
        overlay(clip, raw["frames"], folder / "overlay.mp4")
    if args.raw_only:
        return
    result = s.axes(clip)
    s.save(folder / "axes.json", result)
    print(
        result["count"],
        "samples",
        round(result["duration"], 5),
        "seconds",
        result["warnings"],
    )
    (folder / "motion.glb").write_bytes(s.glb(clip).body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--video", type=Path)
    src.add_argument(
        "--project", type=Path, help="Use all settings from a saved clip.json"
    )
    parser.add_argument("--rig", type=Path)
    parser.add_argument(
        "--animation", type=int, help="Zero-based GLB base animation index"
    )
    parser.add_argument("--insert", type=float, default=0)
    parser.add_argument("--weight", type=float, default=1)
    parser.add_argument("--fade-in", type=float, default=0.1)
    parser.add_argument("--fade-out", type=float, default=0.1)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--end", type=int)
    parser.add_argument("--reference", type=int)
    parser.add_argument("--side", choices=["Right", "Left"], default="Right")
    parser.add_argument("--fps", type=int, default=60, choices=[24, 30, 60])
    parser.add_argument("--gap", choices=["hold", "rest"])
    parser.add_argument("--raw-only", action="store_true")
    parser.add_argument("--overlay", action="store_true")
    try:
        convert(parser.parse_args())
    except (HTTPException, ValueError, OSError) as exc:
        parser.error(str(exc))
