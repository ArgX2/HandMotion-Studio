"""The MCP tools' work (src/agent/session.py), against the real API with synthetic observations."""

import io
import re
from pathlib import Path

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.agent import project, report
from src.agent.client import Api, ApiError
from src.agent.session import Session
from src.api import server as s
from tests.test_orientation import observe, seed

APP_TSX = Path(__file__).parents[1] / "frontend" / "src" / "App.tsx"


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    api = Api()
    api.http = TestClient(s.app, base_url="http://testserver/api")
    return Session(api, data=tmp_path)


@pytest.fixture
def opened(session):
    video = seed(TestClient(s.app), [observe("Right", np.eye(3))] * 6)
    session.api.request("PUT", "/projects/mine", json={"video": video, "start": 0, "end": 5, "rig": "standard", "side": "Right"})
    session.open_project("mine")
    return session


def test_every_editor_setting_has_the_same_default_name():
    ts = APP_TSX.read_text(encoding="utf8")
    block = ts[ts.index("const DEFAULTS: Settings = {") :]
    keys = re.findall(r"^  (\w+):", block[: block.index("\n};")], re.M)
    assert keys and set(keys) == set(project.DEFAULTS)


def test_clip_of_new_and_editor_saved_projects_is_accepted_by_the_server():
    state = project.load({"video": "v", "settings": {"exportTarget": "blend", "arm": {"enabled": True, "strength": 1, "elbow": 10}, "fingerLock": True, "wristShift": [0, 0.1, 0]}})
    clip = s.Clip(**project.clip(state))
    assert clip.arm.elbow_deg == 10 and clip.finger_lock and clip.wrist_shift == [0, 0.1, 0]
    assert state["settings"]["exportTarget"] == "blend"  # what the editor saved is kept


def test_flat_clip_project_keeps_its_arm_and_view():
    state = project.load({"video": "v", "end": 5, "arm": {"enabled": False, "first_person": False}, "finger_curl": 10})
    assert state["settings"]["view"] == "third_person"
    assert state["settings"]["fingerCurl"] == 10 and not state["settings"]["arm"]["enabled"]


def test_adjust_undo_and_refused_values(opened):
    assert "fingerCurls" in opened.adjust({"finger_curls": {"index": 30}})
    before = opened.state
    with pytest.raises(ApiError, match="elbow_deg"):
        opened.adjust({"elbow_deg": 500})
    with pytest.raises(ApiError, match="start/end"):
        opened.adjust({"end": 99})
    assert opened.state == before
    opened.undo()
    assert opened.state["settings"]["fingerCurls"] == {}


def test_look_draws_one_row_per_frame(opened):
    png, caption = opened.look([0, 5])
    assert Image.open(io.BytesIO(png)).size == (972, 700)
    assert "not sent" in caption
    with pytest.raises(ApiError, match="outside"):
        opened.look([6])


def test_save_does_not_replace_the_users_project(opened):
    with pytest.raises(ApiError, match="already exists"):
        opened.save("mine")
    opened.save("agent-copy")
    opened.save("agent-copy")  # its own save may be updated
    assert opened.api.get("/projects/agent-copy")["settings"]["end"] == 5


def test_export(opened, tmp_path):
    target = tmp_path / "out" / "a.glb"
    assert "Wrote" in opened.export("glb", str(target))
    assert target.read_bytes()[:4] == b"glTF"
    with pytest.raises(ApiError, match="exists"):
        opened.export("glb", str(target))
    with pytest.raises(ApiError, match="must end in"):
        opened.export("glb", str(tmp_path / "a.txt"))


def test_sudden_turns_are_reported_once_per_moment():
    still, turned = [0, 0, 0, 1], [float(np.sin(np.pi / 8)), 0, 0, float(np.cos(np.pi / 8))]
    frames = [{"rotations": {"index1": q, "index2": q}} for q in (still, still, turned, still, still)]
    assert [(i, part) for _, i, part in report.jumps(frames, 60)] == [(2, "index")]


def test_look_with_video_pixels_only_when_enabled(opened):
    with av.open(str(opened.data / "clip.mp4"), "w") as out:
        stream = out.add_stream("mpeg4", rate=60)
        stream.cctx.width, stream.cctx.height = opened.meta["width"], opened.meta["height"]
        for i in range(6):
            frame = av.VideoFrame.from_ndarray(np.zeros((stream.cctx.height, stream.cctx.width, 3), np.uint8), format="rgb24")
            frame.pts = i
            out.mux(stream.encode(frame))
        out.mux(stream.encode())
    opened.meta["url"] = "/api/files/clip.mp4"
    opened.send_video = True
    png, caption = opened.look([0, 3])
    assert Image.open(io.BytesIO(png)).size == (972, 700)
    assert "over the video" in caption
