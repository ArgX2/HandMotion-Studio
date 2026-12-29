"""Reduce a motion to its key poses and edit it key by key.

    .venv\\Scripts\\python.exe -m tools.keyposes make NAME --project auto-xxxx
    .venv\\Scripts\\python.exe -m tools.keyposes make NAME --video C:\\clip.mp4 --side Left
    .venv\\Scripts\\python.exe -m tools.keyposes show NAME
    .venv\\Scripts\\python.exe -m tools.keyposes edit NAME changes.json

Everything is written to .data/keyposes/NAME; AI_GUIDE.md there lists the edit commands.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent.client import ApiError  # noqa: E402
from src.agent.session import Session  # noqa: E402
from src.refine import keypack  # noqa: E402
from src.refine.keyposes import Options  # noqa: E402


def main():
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = ask.add_subparsers(dest="what", required=True)
    make = what.add_parser("make")
    make.add_argument("name")
    source = make.add_mutually_exclusive_group(required=True)
    source.add_argument("--project")
    source.add_argument("--video")
    make.add_argument("--side", choices=["Left", "Right"])
    make.add_argument("--tolerance", type=float, default=Options.tolerance, help="degrees; larger keeps fewer keys (default %(default)s)")
    make.add_argument("--ease", type=float, default=Options.ease, help="0 timing as filmed .. 1 the same soft ease everywhere")
    make.add_argument("--overwrite", action="store_true")
    what.add_parser("show").add_argument("name")
    edit = what.add_parser("edit")
    edit.add_argument("name")
    edit.add_argument("changes", help="a JSON list of changes, or a file with one")
    edit.add_argument("--as", dest="save_as", help="leave NAME alone and write the result under this name")
    args = ask.parse_args()
    if args.what == "make":
        session = Session()
        session.open_project(args.project) if args.project else session.open_video(args.video, side=args.side)
        options = Options.detail(args.tolerance, ease=args.ease)
        print(keypack.make(session, args.name, options, args.overwrite))
    elif args.what == "show":
        print(keypack.summary(args.name, keypack.read(args.name)[0]))
    else:
        text = args.changes if args.changes.lstrip().startswith("[") else Path(args.changes).read_text("utf8")
        print(keypack.edit(args.name, json.loads(text), args.save_as))


if __name__ == "__main__":
    try:
        main()
    except (ApiError, OSError, ValueError, RuntimeError) as e:
        raise SystemExit(f"error: {e}")
