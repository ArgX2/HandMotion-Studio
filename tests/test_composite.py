"""T10 regression fixture. Run directly to generate the Blender comparison files."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation as R

from src.core import composition as comp
from src.core import motion
from src.core import rig
from src.api import server as s
from tests.test_pipeline import seed


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


def moving_arm():
    doc, blob = rig.unpack(motion.standard_glb())
    buf = motion.Buffer(doc, blob)
    arm = len(doc["nodes"])
    doc["nodes"].append(
        {"name": "forearm_r", "children": [0], "translation": [0, -0.25, 0]}
    )
    doc["nodes"][0]["translation"] = [0, 0.25, 0]
    doc["scenes"][0]["nodes"][0] = arm
    skin = doc["skins"][0]
    skin["joints"].append(arm)
    skin["skeleton"] = arm
    world = rig.Rig(doc).world
    skin["inverseBindMatrices"] = buf.add(
        [np.linalg.inv(world[i]).T.flatten() for i in skin["joints"]], "MAT4"
    )
    anim = {"name": "ArmBase", "channels": [], "samplers": []}
    doc["animations"] = [anim]
    times = buf.add([0, 2, 4], "SCALAR")

    def channel(node, path, values):
        anim["channels"].append(
            {"target": {"node": node, "path": path}, "sampler": len(anim["samplers"])}
        )
        anim["samplers"].append(
            {
                "input": times,
                "output": buf.add(values, "VEC4" if path == "rotation" else "VEC3"),
            }
        )

    channel(arm, "translation", [[0, -0.25, 0], [0.2, -0.25, 0], [0, -0.25, 0]])
    for node, angle in [(arm, 35), (0, 25), (5, -18), (6, -12), (7, -6), (9, 15)]:
        channel(
            node,
            "rotation",
            R.from_euler("x", [[0], [angle], [0]], degrees=True).as_quat(),
        )
    channel(5, "scale", [[1, 1, 1], [1.1, 1.1, 1.1], [1, 1, 1]])
    return buf.pack()


def scenario(api):
    data = moving_arm()
    info = api.post("/api/rigs", files={"file": ("moving.glb", data)}).json()
    assert info["animations"] == [{"index": 0, "name": "ArmBase", "duration": 4}]
    clip = dict(
        seed(),
        start=120,
        selected=["index1", "index2", "index3"],
        arm={"enabled": False},
        rig=info["id"],
        composite={"animation": 0, "insert": 1},
    )
    return data, clip


def test_composite_ignores_manual_turn_even_when_arm_is_requested(client):
    _, clip = scenario(client)
    clip.update(arm={"enabled": True}, selected=["wrist"])
    plain = client.post("/api/axes", json=clip)
    clip["wrist_offset"] = R.from_euler("y", 80, degrees=True).as_quat().tolist()
    corrected = client.post("/api/axes", json=clip)
    assert plain.is_success and corrected.is_success
    assert "arm" not in corrected.json()
    assert plain.json()["frames"] == corrected.json()["frames"]


def test_T10(client):
    data, clip = scenario(client)
    preview = client.post("/api/axes", json=clip).json()
    combined = client.post("/api/glb", json=clip).content
    doc, blob = rig.unpack(combined)
    before, raw = rig.unpack(data)
    base, out = doc["animations"]
    assert base == before["animations"][0] and blob.startswith(raw)
    assert doc["nodes"] == before["nodes"]
    assert preview["count"] == 120 and preview["composite"]["end"] == 3
    for ch in base["channels"]:
        target = ch["target"]
        if target["node"] not in [5, 6, 7] or target["path"] != "rotation":
            assert ch in out["channels"]
            idx = ch["sampler"]
            assert out["samplers"][idx] == base["samplers"][idx]
    for track in preview["composite"]["tracks"]:
        node = track["node"]
        times, values = comp.rotation_curve(doc, blob, out, node, None)
        assert (
            times.tolist() == track["times"] and values.tolist() == track["rotations"]
        )
        for i, row in enumerate(preview["frames"]):
            q = comp.evaluate(times, values, 1 + i / 60)
            assert np.allclose(q, row["rotations"][track["role"]], atol=3e-6)
        for t in np.linspace(0, 4, 481):
            if 1 < t < 3:
                continue
            q = comp.evaluate(times, values, t)
            expected = comp.evaluate(
                *comp.rotation_curve(doc, blob, base, node, None), t
            )
            assert np.allclose(q, expected, atol=1e-6)
        q = comp.evaluate(times, values, 1.5)
        assert np.degrees(R.from_quat(q).magnitude()) == pytest.approx(30, abs=0.001)
    assert client.get("/api/files/" + clip["rig"] + ".glb").content == data
    for bad in [
        {"animation": 1},
        {"animation": 0, "insert": 2.1},
        {"animation": 0, "weight": 1.1},
    ]:
        assert (
            client.post("/api/glb", json=dict(clip, composite=bad)).status_code == 422
        )


def test_T10_weight(client):
    _, clip = scenario(client)
    clip["composite"].update(weight=0.5, fadeIn=1)
    clip["selected"] = ["index1"]
    res = client.post("/api/axes", json=clip).json()
    q = res["frames"][30]["rotations"]["index1"]
    assert R.from_quat(q).as_rotvec(degrees=True)[0] == pytest.approx(
        -13.5 * 0.75 + 30 * 0.25, abs=0.001
    )
    assert len(res["composite"]["tracks"]) == 1


if __name__ == "__main__":
    out = s.DATA / "T10"
    out.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as temp:
        s.DATA = Path(temp)
        api = TestClient(s.app)
        data, clip = scenario(api)
        (out / "base.glb").write_bytes(data)
        (out / "combined.glb").write_bytes(api.post("/api/glb", json=clip).content)
        (out / "preview.json").write_text(
            json.dumps(api.post("/api/axes", json=clip).json())
        )
    print(out)


def test_T10_missing_channel_and_shared_sampler(client):
    data, clip = scenario(client)
    doc, blob = rig.unpack(data)
    base = doc["animations"][0]
    base["channels"] = [c for c in base["channels"] if c["target"]["node"] != 7]
    shared = next(c["sampler"] for c in base["channels"] if c["target"]["node"] == 6)
    base["channels"].append(
        {"sampler": shared, "target": {"node": 10, "path": "rotation"}}
    )

    def upload():
        clip["rig"] = client.post(
            "/api/rigs", files={"file": ("arm.glb", rig.pack(doc, blob))}
        ).json()["id"]

    upload()
    clip["composite"].update(fadeIn=0, fadeOut=0)
    client.put("/api/projects/T10", json=clip)
    saved = client.get("/api/projects/T10").json()
    assert saved == clip
    out, binary = rig.unpack(client.post("/api/glb", json=saved).content)
    anim = out["animations"][-1]
    assert anim["samplers"][shared] == base["samplers"][shared]
    assert base["channels"][-1] in anim["channels"]
    times, values = comp.rotation_curve(out, binary, anim, 7, None)
    for t in [0.999, 3, 3.5]:
        assert np.allclose(comp.evaluate(times, values, t), [0, 0, 0, 1])
    assert np.degrees(
        R.from_quat(comp.evaluate(times, values, 2.999)).magnitude()
    ) == pytest.approx(59, abs=0.001)
    base["samplers"][shared]["interpolation"] = "STEP"
    upload()
    assert client.post("/api/glb", json=clip).status_code == 422
    clip["selected"] = ["index3"]
    assert client.post("/api/glb", json=clip).is_success
