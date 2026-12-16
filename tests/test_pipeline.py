import itertools
import json
import time
from contextlib import closing

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation as R

from src.core import rig
from src.api import server as s


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


def movie(client, n=6):
    path = s.DATA / "test.mp4"
    with av.open(str(path), "w") as c:
        st = c.add_stream("mpeg4", rate=60)
        st.cctx.width = st.cctx.height = 128
        for i in range(n):
            frame = av.VideoFrame.from_ndarray(
                np.zeros((128, 128, 3), dtype=np.uint8), format="rgb24"
            )
            frame.pts = i
            c.mux(st.encode(frame))
        c.mux(st.encode())
    response = client.post("/api/videos", files={"file": ("a.mp4", path.read_bytes())})
    assert response.is_success, response.text
    return response.json()["id"]


def run(client, span):
    info = client.post("/api/track", json=span).json()
    for _ in range(500):
        if info["status"] != "running":
            break
        time.sleep(0.02)
        info = client.get("/api/jobs/" + info["id"]).json()
    assert info["status"] == "complete", info
    return info


def test_cache(client, monkeypatch):
    key = movie(client)
    span = {"video": key, "start": 1, "end": 5}
    assert run(client, span)["done"] == 5
    monkeypatch.setattr(s, "detector", lambda *a: pytest.fail("cache miss"))
    assert run(client, span)["cached"] == 5
    frames = client.get(f"/api/raw/{key}?start=1&end=5").json()["frames"]
    assert len(frames) == 5 and frames[-1]["time"] == pytest.approx(5 / 60)
    assert frames[0]["hands"] == []
    assert (
        client.get(
            "/api/videos/" + key, headers={"origin": "https://example.org"}
        ).status_code
        == 403
    )


def points(angle=0):
    p = [[0.0, 0.0, 0.0]]
    for j in range(5):
        p.append([(j - 2) * 0.02, 0.08, 0])
        for n in range(1, 4):
            p.append(
                np.asarray(p[-1])
                + R.from_euler("x", angle * n if j == 1 else 0, degrees=True).apply(
                    [0, 0.03, 0]
                )
            )
    return (np.array(p) * [1, -1, -1]).tolist()


def test_T03_T07():
    r = rig.Rig(rig.standard())
    m = r.auto()
    assert len(m) == 16
    solver = rig.Solver(r, m, m, points())
    for name, q in solver.solve(points(90)).items():
        expected = R.from_euler(
            "x", 90 if name.startswith("index") else 0, degrees=True
        )
        assert np.degrees((expected.inv() * R.from_quat(q)).magnitude()) < 0.1


def test_T04(client):
    doc = rig.standard()
    doc["nodes"][6]["name"] = "renamed"
    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(doc))}).json()
    assert "index2" not in info["mapping"]
    data = client.post(
        "/api/map",
        json={"rig": info["id"], "mapping": {"index2": 6}, "locked": ["index2"]},
    ).json()
    assert data["errors"] == {} and data["mapping"]["index2"] == 6
    r = rig.Rig(doc)
    for i in [5, 8]:
        assert r.errors(dict(data["mapping"], index2=i), "Right")


def seed(n=240, missing=(), times=None):
    key = "a" * 64
    times = times or [i / 60 for i in range(n + 1)]
    s.save(s.DATA / (key + ".json"), {"times": times[:-1], "duration": times[-1]})
    with closing(s.database(key)) as db, db:
        for i in range(n):
            hands = (
                []
                if i in missing
                else [{"side": "Right", "score": 1, "world": points(i % 60)}]
            )
            db.execute("INSERT INTO observations VALUES (?,?)", (i, json.dumps(hands)))
    return {
        "video": key,
        "start": 0,
        "end": n - 1,
        "smoothing": 0,
        "outliers": 0,
        "denoise": 0,
    }


def test_T01_T08(client, monkeypatch):
    clip = dict(
        seed(),
        start=120,
        selected=["index1", "index2", "index3"],
        arm={"enabled": False},
    )
    for fps in (24, 30, 60):
        clip.update(fps=fps)
        res = client.post("/api/axes", json=clip).json()
        assert res["duration"] == 2 and res["count"] == 2 * fps
    info = client.get("/api/rigs/standard").json()
    uploaded = client.post(
        "/api/rigs", files={"file": ("skin.glb", client.get(info["url"]).content)}
    ).json()
    clip.update(mapping=uploaded["mapping"], rig=uploaded["id"], smoothing=0.2)
    monkeypatch.setattr(s, "detector", lambda *a: pytest.fail("unnecessary tracking"))
    assert client.put("/api/projects/demo", json=clip).is_success
    first = client.post("/api/glb", json=clip)
    assert first.is_success, first.text
    fresh = TestClient(s.app)
    assert fresh.get("/api/projects").json() == ["demo"]
    saved = fresh.get("/api/projects/demo").json()
    assert saved == clip
    assert first.content == fresh.post("/api/glb", json=saved).content
    doc, _blob = rig.unpack(first.content)
    before, _ = rig.unpack(client.get(info["url"]).content)
    assert doc["nodes"] == before["nodes"] and doc["skins"] == before["skins"]
    anim = doc["animations"][-1]
    assert [ch["target"]["node"] for ch in anim["channels"]] == [5, 6, 7]
    acc = doc["accessors"][anim["samplers"][0]["input"]]
    assert acc["count"] == 121 and acc["max"] == [2]
    clip["mapping"]["index2"] = 5
    assert client.post("/api/glb", json=clip).status_code == 422


def test_T02(client):
    clip = seed(4, times=[0, 0.01, 0.06, 0.09, 0.15])
    clip.update(start=1, end=2)
    out = client.post("/api/axes", json=clip).json()
    assert out["duration"] == pytest.approx(0.08)
    assert out["count"] == 5
    assert np.degrees(
        R.from_quat(out["frames"][-1]["rotations"]["index1"]).magnitude()
    ) == pytest.approx(2)  # absolute curl: the straight reference is the rest pose
    clip.update(start=3, end=3)
    assert client.post("/api/glb", json=clip).is_success


def test_T06(client):
    clip = dict(seed(30, [3, 4, 5, *range(10, 22)]), gap_limit_ms=80)
    res = client.post("/api/axes", json=clip).json()
    assert res["interpolated"] == 3 and sum(f["missing"] for f in res["frames"]) == 12
    assert not s.raw(clip["video"], 3, 3)["frames"][0]["hands"]
    # Gaps no longer block output: they are held automatically and reported.
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    report = json.loads(res.headers["x-handmotion-report"])
    assert report["gaps"]["auto"] and report["gaps"]["mode"] == "hold"
    assert report["gaps"]["missing"] == 12 and report["gaps"]["ranges"][0] == [10, 21]
    assert any("직전 자세 유지" in w or "Missing" in w for w in report["warnings"])
    # Strict mode keeps the old behaviour on request, with a structured code.
    strict = client.post("/api/glb", json=dict(clip, strict=True))
    assert strict.status_code == 422
    assert strict.json()["detail"]["code"] == "OUT_GAP_STRICT"
    clip.update(gap="hold")
    assert client.post("/api/glb", json=clip).is_success
    # Leading frames without a hand take the first detected pose.
    clip.update(start=10)
    res = client.post("/api/glb", json=clip)
    assert res.is_success
    assert client.post("/api/glb", json=dict(clip, gap="rest")).is_success


def test_T11(client, monkeypatch):
    key = movie(client)
    span = s.Span(video=key, start=0, end=5)
    event = s.threading.Event()

    def stop(*args):
        event.set()
        return []

    with monkeypatch.context() as patch:
        patch.setattr(s, "detect", stop)
        info = {"total": 6}
        s.analyze(span, info, event)
        assert info["status"] == "cancelled" and info["done"] == 1
    assert run(client, span.model_dump())["cached"] == 1


def test_T05(client):
    clip = seed(5)
    clip.update(swaps=[[2, 3]], mirrorPreview=True)
    res = client.post("/api/poses", json=clip).json()
    assert [f["rotations"] is None for f in res["frames"]] == [
        False,
        False,
        True,
        True,
        False,
    ]
    assert all(
        f["hands"][0]["side"] == "Right" for f in s.raw(clip["video"], 0, 4)["frames"]
    )


def test_cli_restore(client, monkeypatch):
    import socket
    from argparse import Namespace

    from tools.convert import convert

    def block(*args):
        raise AssertionError("Outbound connection")

    monkeypatch.setattr(socket.socket, "connect", block)
    clip = seed(12)
    path = s.DATA / "input.json"
    s.save(path, clip)
    convert(Namespace(project=path, raw_only=False, overlay=False))
    exported = next((s.DATA / "exports").iterdir())
    assert (exported / "motion.glb").read_bytes()[:4] == b"glTF"
    assert s.read(exported / "axes.json")["count"] == 12


def test_overlay(client):
    from tools.convert import overlay

    key = movie(client)
    clip = s.Clip(video=key, start=2, end=5)
    path = s.DATA / "overlay.mp4"
    rows = [
        {
            "time": i / 60,
            "hands": [
                {
                    "side": "Right",
                    "image": [[0.1 + i * 0.035, 0.5, 0] for i in range(21)],
                }
            ],
        }
        for i in range(4)
    ]
    overlay(clip, rows, path)
    with av.open(str(path)) as src:
        frames = list(src.decode(video=0))
        assert len(frames) == 4
        assert frames[-1].to_ndarray(format="rgb24")[60:69, 12:105, 1].mean() > 75


def test_editor_cross_site_origin(client):
    headers = {
        "Origin": "http://localhost:5173",
        "Sec-Fetch-Site": "cross-site",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }
    response = client.options("/api/track", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == headers["Origin"]
    assert client.get("/api/projects", headers=headers).is_success
    for origin in ["null", "https://example.org", "http://localhost:51730", None]:
        denied = headers.copy()
        if origin is None:
            del denied["Origin"]
        else:
            denied["Origin"] = origin
        assert (
            client.put("/api/projects/denied", headers=denied, json={}).status_code
            == 403
        )
    assert client.get("/api/projects").json() == []


def test_default_selects_every_hand_bone_and_the_arm(client):
    clip = dict(seed(), start=120)
    res = client.post("/api/axes", json=clip).json()
    assert set(res["frames"][0]["rotations"]) == set(rig.ROLES)
    assert res["arm"]["nodes"]
    response = client.post("/api/glb", json=clip)
    assert response.status_code == 200, response.text
    doc, _ = rig.unpack(response.content)
    tracks = doc["animations"][-1]["channels"]
    targets = {(ch["target"]["node"], ch["target"]["path"]) for ch in tracks}
    assert len(targets) == len(tracks)
    rotation_nodes = {
        ch["target"]["node"] for ch in tracks if ch["target"]["path"] == "rotation"
    }
    assert rotation_nodes == set(res["mapping"].values()) | {
        n["node"] for n in res["arm"]["nodes"]
    }


def test_bent_finger_roll_ignores_palm_noise():
    # A bent finger in its own bend plane keeps the same joint frame when the palm frame wobbles.
    import numpy as np

    pts = np.zeros((21, 3))
    for j in range(5):
        for n in range(4):
            pts[j * 4 + 1 + n] = [0.02 * j - 0.04, -0.05 - 0.03 * n, 0]
    for k, (y, z) in enumerate(
        [(-0.08, 0), (-0.11, -0.01), (-0.125, -0.035), (-0.12, -0.065)]
    ):
        pts[5 + k] = [-0.02, y, z]
    a = rig.frames(pts)["index3"]
    tilted = pts.copy()
    tilted[17] += [0, 0, 0.02]  # noisy pinky knuckle changes the palm x axis
    b = rig.frames(tilted)["index3"]
    assert np.degrees(np.arccos(np.clip((a[:, 0] * b[:, 0]).sum(), -1, 1))) < 3


def test_any_hand_follows_flipped_labels(client, monkeypatch):
    clip = dict(seed(), start=120, selected=["index1", "index2", "index3"])
    rows = client.post("/api/axes", json=clip).json()["frames"]
    assert rows[0]["rotations"]
    db = s.database("a" * 64)
    with db:
        for i, h in db.execute("SELECT i, hands FROM observations").fetchall():
            hands = json.loads(h)
            for hand in hands:
                hand["side"] = "Left"
            db.execute(
                "UPDATE observations SET hands=? WHERE i=?", (json.dumps(hands), i)
            )
    db.close()
    # Every label is now Left: the Right default switches to the detected side.
    detected = client.post("/api/axes", json=dict(clip, any_hand=False))
    assert detected.is_success and detected.json()["frames"][0]["rotations"]
    flipped = client.post("/api/axes", json=dict(clip, any_hand=True)).json()
    assert flipped["frames"][0]["rotations"]


@pytest.mark.skipif(not s.find_blender(), reason="Blender is not installed")
def test_fbx_export_through_blender(client):
    res = client.post("/api/fbx", json=dict(seed(), start=120))
    assert res.is_success, res.text
    assert res.content.startswith(b"Kaydara FBX Binary")
    assert len(res.content) > 5000


def test_fbx_without_blender(client, monkeypatch):
    monkeypatch.setattr(s, "find_blender", lambda: None)
    assert client.post("/api/fbx", json=dict(seed(), start=120)).status_code == 501


def test_neutral_hand_has_straight_fingers():
    import numpy as np

    pts = np.random.default_rng(1).normal(0, 0.05, (21, 3))
    flat = np.array(rig.neutral(pts))
    for j in range(1, 5):
        d = [flat[j * 4 + 1 + n + 1] - flat[j * 4 + 1 + n] for n in range(3)]
        for a, b in itertools.pairwise(d):
            assert a @ b / (np.linalg.norm(a) * np.linalg.norm(b)) == pytest.approx(1)
    assert np.allclose(flat[[0, 5, 9, 13, 17]], pts[[0, 5, 9, 13, 17]])


def relabel(sides, near=0.5, far=None):
    """Rewrite stored labels (and wrist positions) frame by frame."""
    db = s.database("a" * 64)
    with db:
        for i, h in db.execute("SELECT i, hands FROM observations").fetchall():
            hands = json.loads(h)
            for hand in hands:
                hand["side"] = sides(i)
                hand["image"] = [[near if far is None or i not in far else 0.9, 0.5, 0]]
            db.execute(
                "UPDATE observations SET hands=? WHERE i=?", (json.dumps(hands), i)
            )
    db.close()


def test_flipped_labels_are_one_hand(client):
    clip = dict(
        seed(), start=120, end=239, selected=["index1"], side="Left", gap_limit_ms=80
    )
    relabel(lambda i: "Right" if 140 <= i < 150 or i == 200 else "Left")
    res = client.post("/api/axes", json=clip).json()
    assert not any("Missing" in w for w in res["warnings"])
    assert not any(f["missing"] for f in res["frames"])
    # explicit opt-out keeps the plain side filter
    strict = client.post("/api/axes", json=dict(clip, any_hand=False)).json()
    assert any(f["missing"] for f in strict["frames"])


def test_flip_rejects_discontinuous_hand(client):
    clip = dict(
        seed(), start=120, end=239, selected=["index1"], side="Left", gap_limit_ms=80
    )
    relabel(lambda i: "Right" if 140 <= i < 150 else "Left", far=set(range(140, 150)))
    res = client.post("/api/axes", json=clip).json()
    assert any(f["missing"] for f in res["frames"])


def test_two_hands_keep_side_filter(client):
    clip = dict(seed(), start=120, end=239, selected=["index1"], side="Left")
    db = s.database("a" * 64)
    with db:
        for i, h in db.execute("SELECT i, hands FROM observations").fetchall():
            hand = json.loads(h)[0]
            mine = dict(hand, side="Left", image=[[0.3, 0.5, 0]])
            other = dict(hand, side="Right", score=2, image=[[0.7, 0.5, 0]])
            db.execute(
                "UPDATE observations SET hands=? WHERE i=?",
                (json.dumps([mine, other] if i % 2 else [other, mine]), i),
            )
    db.close()
    res = client.post("/api/axes", json=clip).json()
    assert not any(f["missing"] for f in res["frames"])
    raw = client.get(f"/api/raw/{clip['video']}?start=120&end=121").json()
    assert raw["sides"] == {"Left": 2, "Right": 2}


def test_single_hand_video_default_side(client):
    clip = dict(seed(), start=120, end=239, selected=["index1"])  # default Right
    relabel(lambda i: "Left")
    raw = client.get(f"/api/raw/{clip['video']}?start=120&end=239").json()
    assert raw["suggested_side"] == "Left" and raw["sides"]["Right"] == 0
    for strict in (True, False):
        res = client.post("/api/axes", json=dict(clip, any_hand=not strict))
        assert res.is_success, res.text
        assert not any(f["missing"] for f in res.json()["frames"])
    assert any(
        "detected Left" in w
        for w in client.post("/api/axes", json=dict(clip, any_hand=False)).json()[
            "warnings"
        ]
    )


def exported_fps_rig():
    """Bone names of a Sketchfab-exported first-person arm rig (names only, no mesh)."""
    nodes = [{"name": "Sketchfab_model", "children": [1]}]

    def add(name, parent, **extra):
        nodes.append({"name": name, **extra})
        i = len(nodes) - 1
        if parent is not None:
            nodes[parent].setdefault("children", []).append(i)
        return i

    nodes[0]["children"] = []
    nodes.clear()
    top = add("Sketchfab_model", None)
    fbx = add("fps-hands.fbx", top)
    root = add("_rootJoint", fbx)
    count = [8]

    def tag(base, side, extra=""):
        count[0] += 1
        return f"{base}.{side}{extra}_{count[0]:02}"

    for side in "RL":
        parent = root
        for base in ("clavicle", "deltoid", "upper_arm", "forearm"):
            parent = add(tag(base, side), parent)
        add(tag("forearm", side, "_end"), parent)
        fore = add(tag("forearm", side, ".001"), root)
        hand = add(tag("hand", side), fore)
        for f in ("pinky", "middle", "ring", "index"):
            p = add(tag("palm_" + f, side), hand)
            for n in (1, 2, 3):
                p = add(tag(f"f_{f}.0{n}", side), p, translation=[0, 0.03, 0])
            add(tag("f_" + f + ".03", side, "_end"), p)
        p = hand
        for n in (1, 2, 3):
            p = add(tag(f"thumb.0{n}", side), p, translation=[0, 0.03, 0])
        add(tag("thumb.03", side, "_end"), p)
    return {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": nodes}


def test_exported_rig_names_are_mapped_per_side():
    doc = exported_fps_rig()
    r = rig.Rig(doc)
    name = lambda i: doc["nodes"][i]["name"]
    for side, tag in (("Right", "R"), ("Left", "L")):
        m = r.auto(side)
        assert set(m) == set(rig.ROLES)
        assert r.errors(m, side) == {}
        assert name(m["wrist"]).startswith(f"hand.{tag}_")
        for f in rig.FINGERS:
            for n in (1, 2, 3):
                bone = name(m[f"{f}{n}"])
                assert bone.startswith(
                    f"thumb.0{n}.{tag}_" if f == "thumb" else f"f_{f}.0{n}.{tag}_"
                )
        # The other hand is never picked, and mixing sides is rejected.
        other = "Left" if side == "Right" else "Right"
        assert r.errors(m, other)
        assert r.ambiguous(side, m) == {}


def test_exported_rig_arm_chain_and_ambiguous_forearm():
    doc = exported_fps_rig()
    r = rig.Rig(doc)
    m = r.auto("Right")
    arm = {row["role"]: row for row in r.arm("Right")}
    assert [
        doc["nodes"][arm[k]["id"]]["name"][:5] for k in ("clavicle", "deltoid")
    ] == [
        "clavi",
        "delto",
    ]
    assert doc["nodes"][arm["upperarm"]["id"]]["name"].startswith("upper_arm.R")
    # forearm.R and forearm.R.001 both match: shown as ambiguous, never silently picked.
    assert arm["forearm"]["ambiguous"] and arm["forearm"]["id"] is None
    assert len(arm["forearm"]["candidates"]) == 2
    st = r.structure("Right", m)
    assert st["hand_under_arm"] is False
    assert st["shared_parent_name"] == "_rootJoint"
    assert st["wrist_parent"] in arm["forearm"]["candidates"]
    # Bone-name edge cases
    assert rig.names("palm_index.R_026") == ("Right", None)
    assert rig.names("f_index.03.R_end_057") == ("Right", None)
    assert rig.names("fps-hands.fbx") == (None, None)
    # Standard names keep working
    assert rig.names("index_02_r") == ("Right", "index2")
    assert rig.names("LeftHandThumb3") == ("Left", "thumb3")
    assert rig.names("mixamorig:RightHand") == ("Right", "wrist")


def test_exported_rig_output_adds_only_finger_tracks(client):
    doc = exported_fps_rig()
    up = client.post("/api/rigs", files={"file": ("a.glb", rig.pack(doc))}).json()
    assert len(up["mapping"]) == len(rig.ROLES)
    assert up["structure"]["hand_under_arm"] is False and up["ambiguous"] == {}
    left = client.post(
        "/api/map", json={"rig": up["id"], "mapping": {}, "locked": [], "side": "Left"}
    ).json()
    assert left["errors"] == {} and left["mapping"]["wrist"] != up["mapping"]["wrist"]


def test_follow_uses_hand_far_from_stale_reference():
    from src.capture import follow

    def hand(side, x):
        return {"side": side, "score": 0.9, "image": [[x, 0.5, 0]]}

    frames = [{"frame": 0, "hands": [hand("Right", 0.1)]}] + [
        {"frame": i, "hands": [hand("Left", 0.9)]} for i in range(1, 12)
    ]
    chosen = follow.pick(frames, "Right")
    assert chosen[1] is None  # sudden jump next to a fresh reference: a different hand
    assert all(chosen[i] for i in range(8, 12))  # reference too old to rule it out
    lead = [{"frame": i, "hands": [hand("Left", 0.9)]} for i in range(10)] + [
        {"frame": 10, "hands": [hand("Right", 0.1)]}
    ]
    assert follow.pick(lead, "Right")[0] is not None


def test_default_clip_bridges_long_gaps_and_holds_edges(client):
    clip = seed(60, [*range(10), *range(20, 40), *range(55, 60)])
    res = client.post("/api/axes", json=clip).json()
    assert not any(f["missing"] for f in res["frames"])
    assert res["interpolated"] > 0 and res["uncertain"] > 0 and res["held"] > 0
    out = client.post("/api/glb", json=clip)
    assert out.is_success, out.text
    report = json.loads(out.headers["x-handmotion-report"])
    assert report["gaps"]["missing"] == 0
