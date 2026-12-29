"""MCP server (stdio): lets an AI agent drive HandMotion Studio.

    .venv\\Scripts\\python.exe src\\agent\\mcp_server.py [--send-video]

--send-video (or HANDMOTION_MCP_VIDEO=1) puts the video pixels of the hand into `look`
pictures, which the agent sends on to its AI company. Off by default.
"""

import os
import sys
import threading
from pathlib import Path
from typing import Literal

# Run by path, from whatever folder the agent is in.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mcp.server import MCPServer  # noqa: E402
from mcp.server.mcpserver import Image  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from src.agent.client import ApiError  # noqa: E402
from src.agent.session import Session  # noqa: E402
from src.core.errors import AppError  # noqa: E402
from src.refine import keypack  # noqa: E402
from src.refine.keyposes import Options  # noqa: E402

INSTRUCTIONS = """HandMotion Studio turns a video of a hand into first-person arm and hand animation.
Work loop: open_video (or open_project to continue the user's work) -> get_report -> look at the
doubtful frames -> adjust -> look again -> save and/or export.
Frame numbers are source video frames, zero-based and inclusive.
Depth is estimated from one camera: judge finger shape by `look`, and tell the user what you could
not verify. `save` writes a project the user can load in the editor; it does not change their
screen by itself.
Key poses: keyposes_make reduces the open project to the few poses that matter, joined by Bezier
timing. Correct those with keyposes_edit (look at the picture, fix poses, drop needless keys, then
shape the timing) instead of touching every frame."""

Finger = Literal["thumb", "index", "middle", "ring", "pinky"]


def build(session):
    server = MCPServer("handmotion", instructions=INSTRUCTIONS, log_level="WARNING")
    lock = threading.Lock()  # one project: calls take turns

    def run(work):
        with lock:
            try:
                return work()
            except (ApiError, OSError, ValueError) as e:
                raise ToolError(str(e)) from e

    @server.tool()
    def open_video(path: str, start: int | None = None, end: int | None = None, side: Literal["Right", "Left"] | None = None, rig_path: str | None = None) -> str:
        """Open an MP4/MOV on this PC, track the hand in frames start..end (default: all) and report.
        side is detected when omitted. rig_path is a GLB/FBX to animate instead of the UE mannequin.
        Tracking a long range can take minutes."""
        return run(lambda: session.open_video(path, start, end, side, rig_path))

    @server.tool()
    def list_projects() -> str:
        """Saved projects, including the editor's autosaves (names starting with auto-)."""
        return run(session.list_projects)

    @server.tool()
    def open_project(name: str) -> str:
        """Continue a saved project, for example the user's latest autosave."""
        return run(lambda: session.open_project(name))

    @server.tool()
    def get_report() -> str:
        """Current settings, frames without or with doubtful poses, sudden joint turns and warnings."""
        return run(lambda: session.settings_text() + "\n" + session.report())

    @server.tool(structured_output=False)
    def look(frames: list[int] | None = None, count: int = 4) -> list:
        """A picture of the result at up to 6 source frames (default: `count` spread over the clip):
        tracked hand | exported result from the video's camera | arm from the side."""

        def work():
            png, caption = session.look(frames, count)
            return [caption, Image(data=png, format="png")]

        return run(work)

    @server.tool()
    def adjust(
        start: int | None = None,
        end: int | None = None,
        side: Literal["Right", "Left"] | None = None,
        both: bool | None = None,
        view: Literal["first_person", "third_person"] | None = None,
        mirror: Literal["auto", "off", "on"] | None = None,
        swaps: list[list[int]] | None = None,
        fps: Literal[24, 30, 60] | None = None,
        smoothing: float | None = None,
        outliers: float | None = None,
        denoise: float | None = None,
        wrist_rotate_deg: list[float] | None = None,
        wrist_shift: list[float] | None = None,
        arm_enabled: bool | None = None,
        elbow_deg: float | None = None,
        elbow_ranges: list[dict] | None = None,
        finger_curl: float | None = None,
        finger_curls: dict[Finger, float] | None = None,
        add_finger_ranges: list[dict] | None = None,
        clear_finger_ranges: bool = False,
        linked_fingers: list[Finger] | None = None,
        finger_lock: bool | None = None,
        finger_free: list[dict] | None = None,
    ) -> str:
        """Change settings (only what you pass; a passed value replaces the old one) and report again.

        start/end: clip range. side/both: which hand. view: camera looked like the character
        (first_person) or faced them. mirror: flip a mirrored video. swaps: [[start,end]] where the
        Left/Right labels are exchanged. smoothing/outliers/denoise: 0..1.
        wrist_rotate_deg: [x,y,z] correction in rig world axes for the whole clip ([0,0,0] removes).
        wrist_shift: [x,y,z] metres, each -1..1 (needs the arm). elbow_deg: -90..90, + away from body.
        elbow_ranges: [{start,end,deg}]. finger_curl(s): -90..90 degrees, + closes.
        add_finger_ranges: [{start,end,finger,mode}] with mode "bridge" (interpolate across a glitch),
        "curl" (add `curl` degrees), "copy" (hold the pose of frame `ref`) or "keys"
        (`keys`: [[frame, closed 0..100]]). finger_lock: forbid sideways/twisting joints, except
        finger_free: [{start,end,fingers}].
        """
        changes = dict(locals())
        return run(lambda: session.adjust(changes))

    @server.tool()
    def undo() -> str:
        """Take back the last adjust."""
        return run(session.undo)

    @server.tool()
    def save(name: str | None = None, overwrite: bool = False) -> str:
        """Save as a project the user can load in the editor. name: letters, digits, _ and -."""
        return run(lambda: session.save(name, overwrite))

    @server.tool()
    def export(format: Literal["blend", "ue5", "fbx", "glb", "axes"], path: str | None = None, overwrite: bool = False) -> str:
        """Write the animation file (default folder: .data/exports). blend/ue5/fbx need Blender."""
        return run(lambda: session.export(format, path, overwrite))

    def sheet(name, text):
        path = keypack.folder(name) / ("keyposes_video.png" if session.send_video else "keyposes.png")
        if not path.is_file():
            path = path.with_name("keyposes.png")
        return [text, Image(data=path.read_bytes(), format="png")]

    def refine(work):
        def guarded():
            try:
                return work()
            except (RuntimeError, AppError) as e:
                raise ToolError(str(e)) from e

        return run(guarded)

    @server.tool(structured_output=False)
    def keyposes_make(name: str, tolerance: float = 12, overwrite: bool = False) -> list:
        """Reduce the open project to its essential poses (0-1-2-3-4-5-4-3 becomes 0, 5, 3) joined by
        Bezier timing, and write .data/keyposes/<name> with a .blend that holds only those keys, an
        FBX, a GLB and a guide. tolerance: degrees; larger keeps fewer keys. One hand only."""
        return refine(lambda: sheet(name, keypack.make(session, name, Options.detail(tolerance), overwrite)))

    @server.tool(structured_output=False)
    def keyposes_show(name: str) -> list:
        """The keys of a motion as a table and a picture, with a check for limits and overlapping fingers."""
        return refine(lambda: sheet(name, keypack.summary(name, keypack.read(name)[0])))

    @server.tool(structured_output=False)
    def keyposes_edit(name: str, changes: list[dict], save_as: str | None = None) -> list:
        """Change key poses, rebuild every file and show the result. Changes run in order; keys are
        renumbered after add and delete, so work from the last key to the first.
        {op:"bend",key,finger,percent 0 straight..100 closed | degrees:[knuckle,middle,tip]},
        {op:"turn",key,bone,degrees:[x,y,z]}, {op:"copy",key,from}, {op:"track",key,finger or none: as tracked at that moment}, {op:"move",key,seconds},
        {op:"ease",key or "all",curve:"filmed" (each finger as tracked)|"soft"|"linear"|"accelerate"|"arrive"|"snap"|"hold"|[x1,y1,x2,y2]},
        {op:"delete",key}, {op:"add",seconds}, {op:"feel",elastic 0..2: inertia of the fingers, snap 0..2: counter-move, overshoot and settling of the wrist, flow 0..2: filmed drift and loose joints on top of the keys, tension 0..2: muscles and tendons tying the joints together}. Add track:"wrist" or track:"arm" for those keys.
        save_as keeps the original and writes the result under a new name."""
        return refine(lambda: sheet(save_as or name, keypack.edit(name, changes, save_as)))

    return server


if __name__ == "__main__":
    send = "--send-video" in sys.argv[1:] or os.environ.get("HANDMOTION_MCP_VIDEO") == "1"
    build(Session(send_video=send)).run()
