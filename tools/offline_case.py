"""Child only. Invoked from the staged temporary copy in offline_windows.py."""

import contextlib
import hashlib
import json
import os
import socket
import sys
import time
import traceback
from pathlib import Path


def offline():
    import _winapi
    import ctypes as c

    if not __debug__:
        raise RuntimeError("Assertions must be enabled for this test")
    token = c.c_void_p()
    check = c.windll.advapi32
    assert check.OpenProcessToken(
        c.c_void_p(_winapi.GetCurrentProcess()), 8, c.byref(token)
    )
    try:
        flag = c.c_uint()
        size = c.c_uint()
        assert (
            check.GetTokenInformation(token, 29, c.byref(flag), 4, c.byref(size))
            and flag.value == 1
        )
        # TokenCapabilities must be empty before attempting the negative control.
        caps = c.create_string_buffer(64)
        assert check.GetTokenInformation(token, 30, caps, len(caps), c.byref(size))
        assert int.from_bytes(caps.raw[:4], "little") == 0
    finally:
        _winapi.CloseHandle(token.value)
    with socket.socket() as sock:
        sock.settimeout(2)
        error = sock.connect_ex(("192.0.2.1", 443))
        print("AppContainer TCP probe", error)
        assert error == 10013, error


def poll(api, key, min_done=None):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        info = api.get("/api/jobs/" + key).json()
        if info["status"] != "running" or min_done and info["done"] >= min_done:
            return info
        time.sleep(0.01)
    raise TimeoutError(key)


def run(stage):
    offline()
    import av
    from fastapi.testclient import TestClient
    from PIL import Image

    from src.core import rig
    from src.api import server as s

    os.environ.pop("MPLCONFIGDIR", None)
    api = TestClient(s.app)
    project = "/api/projects/offline"
    if stage == "interrupt":
        assert (
            hashlib.sha256(Path("fixture.jpg").read_bytes()).hexdigest()
            == "ecf8ca2611d08fa25948a4fc10710af9120e88243a54da6356bacea17ff3e36e"
        )
        image = Image.open("fixture.jpg").convert("RGB")
        with av.open("take.mp4", "w") as dst:
            stream = dst.add_stream("mpeg4", rate=60)
            stream.cctx.width, stream.cctx.height = image.size
            for i in range(36):
                frame = av.VideoFrame.from_image(image)
                frame.pts = i
                dst.mux(stream.encode(frame))
            dst.mux(stream.encode())
        key = api.post(
            "/api/videos", files={"file": ("take.mp4", Path("take.mp4").read_bytes())}
        ).json()["id"]
        clip = {"video": key, "start": 0, "end": 35, "side": "Right", "reference": 0}
        assert api.put(project, json=clip).is_success
        saved = s.DATA / "projects/project-offline.json"
        before = saved.read_bytes()
        task = api.post("/api/track", json=clip).json()["id"]
        progress = poll(api, task, 3)
        assert progress["status"] == "running", progress
        assert api.delete("/api/jobs/" + task).is_success
        status = poll(api, task)
        print(status)
        assert status["status"] == "cancelled" and 3 <= status["done"] < 36
        assert Path(os.environ["MPLCONFIGDIR"]).parent == s.DATA
        assert saved.read_bytes() == before
        prefix = api.get(f"/api/raw/{key}?start=0&end={status['done'] - 1}").json()[
            "frames"
        ]
        assert len(prefix) == status["done"]
        s.save(Path("expected.json"), {"saved": before.decode(), "prefix": prefix})
    else:
        expected = json.loads(Path("expected.json").read_bytes())
        clip = api.get(project).json()
        assert clip == json.loads(expected["saved"])["state"]
        prefix = expected["prefix"]
        status = poll(api, api.post("/api/track", json=clip).json()["id"])
        print(status)
        assert (
            status["status"] == "complete"
            and status["cached"] == len(prefix)
            and status["done"] == 36
        )
        raw = api.get(f"/api/raw/{clip['video']}?start=0&end=35")
        Path("raw.json").write_bytes(raw.content)
        frames = json.loads(Path("raw.json").read_bytes())["frames"]
        assert frames[: len(prefix)] == prefix
        assert len(frames) == 36 and all(
            len(row["hands"][0]["world"]) == 21 and len(row["hands"][0]["image"]) == 21
            for row in frames
        )
        Path("axes.json").write_bytes(api.post("/api/axes", json=clip).content)
        axes = json.loads(Path("axes.json").read_bytes())
        assert axes["count"] == 36 and not any(row["missing"] for row in axes["frames"])
        output = api.post("/api/glb", json=clip)
        assert output.is_success, output.text
        Path("motion.glb").write_bytes(output.content)
        doc, _ = rig.unpack(Path("motion.glb").read_bytes())
        assert len(doc["animations"][-1]["channels"]) == len(s.FINGER_ROLES)
        assert (s.DATA / "projects/project-offline.json").read_bytes() == expected[
            "saved"
        ].encode()
        assert poll(api, api.post("/api/track", json=clip).json()["id"])["cached"] == 36
        print(
            "36/36 measured, 36 cached, all finger GLB channels, saved project unchanged"
        )


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    if root != Path.cwd() or not root.name.startswith("handmotion-t11-"):
        raise RuntimeError("Run offline_windows.py")
    os.environ["TEMP"] = os.environ["TMP"] = str(root)
    with (
        open("result.log", "w", encoding="utf-8", buffering=1) as log,
        contextlib.redirect_stdout(log),
        contextlib.redirect_stderr(log),
    ):
        try:
            run(sys.argv[1])
            print(sys.argv[1], "OK")
        except Exception:  # noqa: BLE001 - relay the child traceback to the parent
            traceback.print_exc()
            sys.exit(1)
