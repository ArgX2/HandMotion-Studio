"""Exercise the Windows launcher and editor wire contract with real loopback HTTP."""

import hashlib
import os
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import av
import httpx
from PIL import Image

import rig

ROOT = Path(__file__).resolve().parent


def stage(dest):
    # Separate project and cache. Reuse the installed interpreter and libraries.
    for name in (
        "start.cmd",
        "hand.task",
        "requirements.txt",
        "server.py",
        "armrig.py",
        "composition.py",
        "errors.py",
        "fbxio.py",
        "follow.py",
        "motion.py",
        "outputs.py",
        "rig.py",
        "tracking.py",
        "validate.py",
        "blender_fbx.py",
        "blender_fbx_in.py",
        "tools/fetch_detector.ps1",
        *(["rtmdet_hand.onnx"] if (ROOT / "rtmdet_hand.onnx").is_file() else []),
        ".venv/pyvenv.cfg",
        ".venv/installed.txt",
        ".venv/Scripts/python.exe",
    ):
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    site = dest / ".venv/Lib/site-packages"
    site.mkdir(parents=True)
    (site / "installed.pth").write_text(
        str(ROOT / ".venv/Lib/site-packages") + "\n", encoding="utf-8"
    )
    assert (dest / ".venv/installed.txt").read_bytes() == (
        dest / "requirements.txt"
    ).read_bytes(), "Run start.cmd test first"


@contextmanager
def running(dest):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with (dest / "server.log").open("w") as log:
        process = subprocess.Popen(
            ["cmd.exe", "/d", "/c", r".\start.cmd", "server"],
            cwd=dest,
            env={**os.environ, "UVICORN_PORT": str(port)},
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            with httpx.Client(base_url=origin, trust_env=False, timeout=30) as api:
                for _ in range(200):
                    if process.poll() is not None:
                        break
                    try:
                        if api.get("/api/health").json() == {"ok": True}:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)
                else:
                    raise TimeoutError("Startup timed out")
                if process.poll() is not None:
                    raise RuntimeError("Launcher stopped")
                print("Listening", origin)
                yield api
        finally:
            if process.poll() is None:
                # Only the cmd process we started and its venv/uvicorn children.
                subprocess.run(
                    ["taskkill.exe", "/pid", str(process.pid), "/t", "/f"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
                process.wait(timeout=10)


def video(path):
    image = ROOT / ".data/T11-hand.jpg"
    assert (
        hashlib.sha256(image.read_bytes()).hexdigest()
        == "ecf8ca2611d08fa25948a4fc10710af9120e88243a54da6356bacea17ff3e36e"
    )
    still = Image.open(image).convert("RGB")
    with av.open(str(path), "w") as out:
        stream = out.add_stream("libx264", rate=60)
        stream.cctx.width, stream.cctx.height = still.size
        stream.cctx.pix_fmt = "yuv420p"
        for i in range(250):
            frame = av.VideoFrame.from_image(still)
            frame.pts = i
            out.mux(stream.encode(frame))
        out.mux(stream.encode())
    return path.read_bytes()


def track(api, span):
    job = api.post("/api/track", json=span).raise_for_status().json()
    for _ in range(600):
        if job["status"] != "running":
            break
        time.sleep(0.05)
        job = api.get("/api/jobs/" + job["id"]).raise_for_status().json()
    print("Track", job)
    assert job["status"] == "complete" and job["done"] == job["total"] == 120
    return job["cached"]


def workflow(dest):
    data = video(dest / "source.mp4")
    with running(dest) as api:
        editor = "http://localhost:5173"
        api.headers.update({"Origin": editor, "Sec-Fetch-Site": "cross-site"})
        preflight = api.options(
            "/api/track",
            headers={
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert (
            preflight.status_code == 200
            and preflight.headers["access-control-allow-origin"] == editor
        ), preflight.text
        assert (
            api.get(
                "/api/projects", headers={"Origin": "https://example.org"}
            ).status_code
            == 403
        )
        meta = (
            api.post("/api/videos", files={"file": ("검지.mp4", data, "video/mp4")})
            .raise_for_status()
            .json()
        )
        assert (
            meta["codec"] == "h264"
            and len(meta["times"]) == 250
            and abs(meta["fps"] - 60) < 1e-6
        )
        part = api.get(meta["url"], headers={"Range": "bytes=8-63"})
        assert (
            part.status_code == 206
            and part.content == data[8:64]
            and part.headers["content-type"] == "video/mp4"
        )
        span = {"video": meta["id"], "start": 120, "end": 239}
        assert api.post("/api/track", json=dict(span, end=250)).status_code == 422
        assert track(api, span) == 0
        raw_url = f"/api/raw/{meta['id']}?start=120&end=239"
        frames = api.get(raw_url).raise_for_status().json()["frames"]
        assert [r["frame"] for r in frames] == list(range(120, 240))
        assert all(
            len(r["hands"][0]["world"]) == len(r["hands"][0]["image"]) == 21
            for r in frames
        )
        assert api.get(raw_url.replace("start=120", "start=119")).status_code == 409
        standard = api.get("/api/rigs/standard").raise_for_status().json()
        doc, blob = rig.unpack(api.get(standard["url"]).raise_for_status().content)
        joint = standard["mapping"]["index2"]
        doc["nodes"][joint]["name"] = "renamedJoint"
        model = rig.pack(doc, blob)
        custom = (
            api.post(
                "/api/rigs", files={"file": ("test.glb", model, "model/gltf-binary")}
            )
            .raise_for_status()
            .json()
        )
        assert "index2" not in custom["mapping"]
        locked = ["index2"]
        mapping = (
            api.post(
                "/api/map",
                json={
                    "rig": custom["id"],
                    "mapping": {"index2": joint},
                    "locked": locked,
                    "side": "Right",
                },
            )
            .raise_for_status()
            .json()
        )
        assert not mapping["errors"] and mapping["mapping"]["index2"] == joint
        selected = ["index1", "index2", "index3"]
        clip = dict(
            span,
            rig=custom["id"],
            mapping=mapping["mapping"],
            selected=selected,
            reference=120,
            side="Right",
            fps=60,
            smoothing=0.2,
            gap=None,
        )
        for fps in [24, 30, 60]:
            axes = (
                api.post("/api/axes", json=dict(clip, fps=fps))
                .raise_for_status()
                .json()
            )
            assert (
                axes["count"] == 2 * fps
                and axes["duration"] == 2
                and list(axes["frames"][0]["rotations"]) == selected
            )
        response = api.post("/api/glb", json=clip).raise_for_status()
        assert response.headers["content-type"] == "model/gltf-binary"
        exported = response.content
        output, _ = rig.unpack(exported)
        anim = output["animations"][-1]
        assert [ch["target"] for ch in anim["channels"]] == [
            {"node": clip["mapping"][k], "path": "rotation"} for k in selected
        ]
        assert (
            output["nodes"] == doc["nodes"]
            and output["accessors"][anim["samplers"][0]["input"]]["count"] == 121
        )
        state = {
            "version": 1,
            "mode": "custom",
            "locked": locked,
            "excluded": [],
            "tracked": {"start": 120, "end": 239},
            "ui": {"loop": True, "speed": 0.5},
            "settings": clip.copy(),
        }
        for k in ("video", "mapping", "rig"):
            state[k] = state["settings"].pop(k)
        assert (
            api.put("/api/projects/demo", json=state).raise_for_status().json() == state
        )
    with running(dest) as api:
        api.headers.update(
            {"Origin": str(api.base_url).rstrip("/"), "Sec-Fetch-Site": "same-origin"}
        )
        assert api.get("/api/projects").raise_for_status().json() == ["demo"]
        saved = api.get("/api/projects/demo").raise_for_status().json()
        assert saved == state
        assert (
            api.get("/api/videos/" + saved["video"]).raise_for_status().json() == meta
        )
        assert api.get("/api/rigs/" + saved["rig"]).raise_for_status().json() == custom
        assert api.get(custom["url"]).raise_for_status().content == model
        assert track(api, span) == 120
        restored = dict(
            saved["settings"],
            video=saved["video"],
            mapping=saved["mapping"],
            rig=saved["rig"],
        )
        assert api.get(raw_url).raise_for_status().json()["frames"] == frames
        assert api.post("/api/axes", json=restored).raise_for_status().json() == axes
        assert (
            api.post("/api/glb", json=restored).raise_for_status().content == exported
        )
        print("HTTP P0 OK: 120 frames, 3 channels, restored project and GLB identical")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with tempfile.TemporaryDirectory(dir=ROOT / ".data", prefix="http-check-") as tmp:
        folder = Path(tmp)
        stage(folder)
        try:
            workflow(folder)
        except Exception:
            if (folder / "server.log").exists():
                print((folder / "server.log").read_text(errors="replace")[-1600:])
            raise
