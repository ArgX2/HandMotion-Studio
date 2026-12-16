"""Every damaged or unusual rig must give a coded Korean message, never a 500."""

import json
import struct

import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.core import errors
from src.export import fbxio
from src.core import rig
from src.api import server as s
from src.core import validate
from tests.test_arm import arm_rig


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app, raise_server_exceptions=False)


def post(client, data, name="rig.glb"):
    return client.post("/api/rigs", files={"file": (name, data)})


def code(res):
    return res.json()["detail"]["code"]


def skinned(doc, joints=None):
    nodes = doc["nodes"]
    doc["skins"] = [{"joints": list(range(len(nodes))) if joints is None else joints}]
    return doc


def korean(text):
    return any("가" <= c <= "힣" for c in text)


def test_valid_rig_upload_reports_warnings_not_errors(client):
    res = post(client, rig.pack(arm_rig("R")))
    assert res.is_success
    check = res.json()["validation"]
    assert check["ok"] and {w["code"] for w in check["warnings"]} == {"RIG_NO_SKIN"}
    assert res.json()["source"] == "glb"


def test_binary_damage_each_has_its_own_code(client):
    good = rig.pack(arm_rig("R"), b"\0" * 8)
    cases = {
        "GLB_TRUNCATED": good[:10],
        "GLB_LENGTH_MISMATCH": good[:-4],
        "GLB_CHUNK_LENGTH": good[:12] + struct.pack("<I", 10**6) + good[16:],
        "GLB_VERSION": good[:4] + struct.pack("<I", 1) + good[8:],
        "FILE_MAGIC": b"gltf" + good[4:],
    }
    for expected, data in cases.items():
        res = post(client, data)
        assert res.status_code in (413, 422), (expected, res.status_code)
        detail = res.json()["detail"]
        assert detail["code"] == expected, (expected, detail)
        assert (
            korean(detail["message"]) and detail["fix"] and "Traceback" not in res.text
        )
    # JSON that does not parse, with a correct header and length
    body = b"{not json" + b" " * 7
    broken = (
        struct.pack("<4sII", b"glTF", 2, 20 + len(body))
        + struct.pack("<I4s", len(body), b"JSON")
        + body
    )
    assert code(post(client, broken)) == "GLB_JSON_INVALID"
    body = b"[1, 2]" + b" " * 2
    arr = (
        struct.pack("<4sII", b"glTF", 2, 20 + len(body))
        + struct.pack("<I4s", len(body), b"JSON")
        + body
    )
    assert code(post(client, arr)) == "GLB_JSON_INVALID"
    # a BIN chunk longer than the file
    glb = rig.pack(arm_rig("R"), b"\0" * 8)
    start = 20 + struct.unpack_from("<I", glb, 12)[0]
    cut = glb[:start] + struct.pack("<I4s", 999, b"BIN\0") + glb[start + 8 :]
    assert code(post(client, cut)) == "GLB_CHUNK_LENGTH"


def test_file_level_checks(client, monkeypatch):
    assert code(post(client, b"x", "rig.txt")) == "FILE_EXTENSION"
    assert code(post(client, b"", "rig.glb")) == "FILE_EMPTY"
    assert code(post(client, b"x" * 100, "rig.fbx")) == "FILE_MAGIC"
    monkeypatch.setattr(validate, "MAX_RIG_BYTES", 100)
    monkeypatch.setattr(s.validate, "MAX_RIG_BYTES", 100)
    res = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(arm_rig("R")))})
    assert res.status_code == 413 and code(res) == "FILE_TOO_LARGE"
    assert res.json()["detail"]["fallback"] == "standard"
    assert not list(s.DATA.glob("*.glb"))  # nothing is kept for a refused upload


def test_video_extension_is_refused_with_a_code(client):
    res = client.post("/api/videos", files={"file": ("a.avi", b"123")})
    assert res.status_code == 422 and code(res) == "FILE_EXTENSION"


def rig_issues(doc):
    errs, warns, _ = validate.check_rig_doc(doc)
    return {e.code for e in errs}, {w.code for w in warns}


def test_rig_structure_checks():
    ok = arm_rig("R")
    assert rig_issues(skinned(arm_rig("R"))) == (set(), set())
    assert rig_issues(ok) == (set(), {"RIG_NO_SKIN"})
    assert rig_issues({"nodes": []})[0] == {"RIG_NO_JOINTS"}
    assert rig_issues(skinned(arm_rig("R"), joints=[]))[0] == {"RIG_NO_JOINTS"}
    assert rig_issues(skinned(arm_rig("R"), joints=[0, 999]))[0] == {
        "RIG_JOINT_MISSING"
    }
    two = skinned(arm_rig("R"))
    two["skins"].append({"joints": [0, 1]})
    assert rig_issues(two) == (set(), {"RIG_MULTI_SKIN"})
    loop = skinned(arm_rig("R"))
    base = len(loop["nodes"])
    loop["nodes"] += [
        {"name": "a", "children": [base + 1]},
        {"name": "b", "children": [base]},
    ]
    assert rig_issues(loop)[0] == {"RIG_CYCLE"}
    twice = skinned(arm_rig("R"))
    twice["nodes"][0]["children"].append(5)
    assert rig_issues(twice)[0] == {"RIG_INVALID_HIERARCHY"}
    out = skinned(arm_rig("R"))
    out["nodes"][0]["children"].append(10**5)
    assert rig_issues(out)[0] == {"RIG_INVALID_HIERARCHY"}


def test_unsupported_extensions_animation_and_scale():
    for ext in (
        "KHR_draco_mesh_compression",
        "EXT_meshopt_compression",
        "KHR_texture_basisu",
    ):
        doc = skinned(arm_rig("R"))
        doc["extensionsRequired"] = [ext]
        assert rig_issues(doc)[0] == {"GLB_UNSUPPORTED_EXTENSION"}, ext
    doc = skinned(arm_rig("R"))
    doc["extensionsUsed"] = ["EXT_meshopt_compression"]
    assert rig_issues(doc) == (set(), {"GLB_UNSUPPORTED_EXTENSION_USED"})
    doc = skinned(arm_rig("R"))
    doc["animations"] = [{"channels": [], "samplers": []}]
    assert rig_issues(doc) == (set(), {"RIG_HAS_ANIMATION"})
    doc = skinned(arm_rig("R"))
    doc["nodes"][3]["scale"] = [1, 2, 1]
    assert rig_issues(doc) == (set(), {"RIG_NONUNIFORM_SCALE"})
    doc = skinned(arm_rig("R"))
    doc["nodes"][3]["scale"] = [-1, 1, 1]
    assert rig_issues(doc) == (set(), {"RIG_NEGATIVE_SCALE"})


def test_duplicate_names_suggest_exclusion():
    doc = skinned(arm_rig("R"))
    doc["nodes"][6]["name"] = doc["nodes"][5]["name"]
    _errs, warns, _ = validate.check_rig_doc(doc)
    dup = next(w for w in warns if w.code == "RIG_DUPLICATE_NAMES")
    assert dup.fallback == errors.EXCLUDE and dup.data["exclude"] == [6]


def test_too_many_bones():
    doc = {"nodes": [{"name": f"n{i}"} for i in range(validate.BONE_LIMIT + 1)]}
    doc["nodes"][0]["children"] = list(range(1, len(doc["nodes"])))
    assert "RIG_TOO_MANY_BONES" in rig_issues(skinned(doc))[0]
    doc["nodes"] = doc["nodes"][: validate.BONE_WARN + 5]
    doc["nodes"][0]["children"] = list(range(1, len(doc["nodes"])))
    assert "RIG_MANY_BONES" in rig_issues(skinned(doc))[1]


def test_unsupported_rig_upload_returns_message_and_fallback(client):
    doc = skinned(arm_rig("R"))
    doc["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    res = post(client, rig.pack(doc))
    assert res.status_code == 422
    detail = res.json()["detail"]
    assert (
        detail["code"] == "GLB_UNSUPPORTED_EXTENSION"
        and detail["fallback"] == "standard"
    )
    assert "Draco" in detail["message"] and detail["where"] and detail["fix"]


def test_mirrored_scale_hand_gives_scale_error_not_500(client):
    doc = skinned(arm_rig("R"))
    for node in doc["nodes"]:
        if node["name"].startswith("hand.R"):
            node["scale"] = [-1, 1, 1]
    info = post(client, rig.pack(doc)).json()
    assert any(
        w["code"] == "RIG_NEGATIVE_SCALE" for w in info["validation"]["warnings"]
    )
    from tests.test_pipeline import seed

    clip = dict(seed(), rig=info["id"], selected=["index1"])
    res = client.post("/api/axes", json=clip)
    assert res.status_code == 422 and code(res) == "RIG_SCALE_UNSUPPORTED"
    assert res.json()["detail"]["fallback"] == "numeric"


def test_internal_failures_never_leak(client, monkeypatch):
    def boom(*args):
        raise RuntimeError("secret C:/Users/someone/trace")

    monkeypatch.setattr(s, "load_rig", boom)
    res = client.get("/api/rigs/standard")
    assert res.status_code == 500
    assert code(res) == "INTERNAL"
    assert (
        "secret" not in res.text
        and "Traceback" not in res.text
        and "RuntimeError" not in res.text
    )


def test_bad_request_body_is_structured(client):
    res = client.post("/api/axes", json={"video": "x", "start": -1, "end": 2})
    assert res.status_code == 422 and code(res) == "REQUEST_INVALID"
    assert korean(res.json()["detail"]["message"])


def test_fbx_needs_blender_with_install_help(client, monkeypatch):
    monkeypatch.setattr(s, "find_blender", lambda: None)
    fbx = b"Kaydara FBX Binary  \x00" + b"\0" * 100
    res = client.post("/api/rigs", files={"file": ("rig.fbx", fbx)})
    assert res.status_code == 501 and code(res) == "FBX_BLENDER_MISSING"
    assert "Blender" in res.json()["detail"]["fix"]
    caps = client.get("/api/capabilities").json()
    assert caps["blender"]["available"] is False and caps["blender"]["install"]


@pytest.mark.skipif(not fbxio.find_blender(), reason="Blender is not installed")
def test_unreadable_fbx_is_a_coded_error(client):
    res = client.post(
        "/api/rigs",
        files={"file": ("rig.fbx", b"Kaydara FBX Binary  \x00" + b"\x01" * 400)},
    )
    assert res.status_code == 422 and code(res) in (
        "FBX_READ_FAILED",
        "FBX_NO_ARMATURE",
    )
    assert "Traceback" not in res.text


def test_output_verification_catches_bad_files():
    doc = arm_rig("R")
    good = None
    from src.core.motion import Buffer, animate

    result = {
        "frames": [
            {"time": i / 60, "rotations": {"index1": [0, 0, 0, 1]}} for i in range(4)
        ],
        "duration": 4 / 60,
        "count": 4,
        "fps": 60,
    }
    r = rig.Rig(doc)
    m = {
        "index1": next(
            i for i, n in enumerate(r.nodes) if n["name"].startswith("f_index.01")
        )
    }
    good = animate(json.loads(json.dumps(doc)), b"", m, result)
    problems, checked = validate.verify_output(
        good, {"nodes": len(doc["nodes"]), "duration": 4 / 60, "fps": 60, "channels": 1}
    )
    assert problems == [] and checked["keyframes"] == 5
    assert validate.verify_output(
        good, {"nodes": 3, "duration": 4 / 60, "fps": 60, "channels": 1}
    )[0]
    assert validate.verify_output(
        good, {"nodes": len(doc["nodes"]), "duration": 9, "fps": 60, "channels": 1}
    )[0]
    assert validate.verify_output(
        good, {"nodes": len(doc["nodes"]), "duration": 4 / 60, "fps": 60, "channels": 5}
    )[0]
    bad = animate(
        json.loads(json.dumps(doc)),
        b"",
        m,
        dict(
            result,
            frames=[
                {"time": i / 60, "rotations": {"index1": [0, 0, 0, 2 if i == 1 else 1]}}
                for i in range(4)
            ],
        ),
    )
    assert any(
        "정규화" in p
        for p in validate.verify_output(bad, {"nodes": len(doc["nodes"]), "fps": 60})[0]
    )
    nan = animate(
        json.loads(json.dumps(doc)),
        b"",
        m,
        dict(
            result,
            frames=[
                {
                    "time": i / 60,
                    "rotations": {"index1": [0, 0, 0, float("nan") if i == 2 else 1]},
                }
                for i in range(4)
            ],
        ),
    )
    assert any(
        "NaN" in p
        for p in validate.verify_output(nan, {"nodes": len(doc["nodes"]), "fps": 60})[0]
    )
    unsorted = animate(
        json.loads(json.dumps(doc)),
        b"",
        m,
        dict(
            result,
            frames=[
                {"time": t, "rotations": {"index1": [0, 0, 0, 1]}}
                for t in (0, 0.02, 0.01, 0.03)
            ],
        ),
    )
    assert any(
        "시각" in p
        for p in validate.verify_output(
            unsorted, {"nodes": len(doc["nodes"]), "fps": 60}
        )[0]
    )
    assert Buffer and np
