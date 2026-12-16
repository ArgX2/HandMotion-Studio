"""Hand modes: right only, left only, both hands, and label/crossing robustness (synthetic observations)."""

import json
from contextlib import closing

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation as R

from src.capture import follow
from src.core import rig
from src.api import server as s
from tests.test_pipeline import points

KEY = "b" * 64


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


def hand(side, x, angle=0, score=1.0):
    p = np.array(points(angle)) * ([1, 1, 1] if side == "Right" else [-1, 1, 1])
    return {
        "side": side,
        "score": score,
        "world": p.tolist(),
        "image": [[x, 0.5, 0], [x, 0.4, 0]],
    }


def seed_two(n=120, make=None):
    """make(i) -> list of hands for frame i."""
    times = [i / 60 for i in range(n + 1)]
    s.save(s.DATA / (KEY + ".json"), {"times": times[:-1], "duration": times[-1]})
    with closing(s.database(KEY)) as db, db:
        for i in range(n):
            db.execute(
                "INSERT INTO observations VALUES (?,?)", (i, json.dumps(make(i)))
            )
    return {
        "video": KEY,
        "start": 0,
        "end": n - 1,
        "smoothing": 0,
        "outliers": 0,
        "denoise": 0,
        "selected": ["index1", "index2", "index3"],
        "arm": {"enabled": False},
    }


def both_hands(i):
    # negative: the fingers close toward the palm (positive would bend them backwards)
    return [hand("Right", 0.7, -(i % 60)), hand("Left", 0.3, -((i * 2) % 60))]


def targets(glb):
    doc, _ = rig.unpack(glb)
    return {ch["target"]["node"] for ch in doc["animations"][-1]["channels"]}, doc


def test_standard_rig_has_both_hands_and_arms(client):
    info = client.get("/api/rigs/standard").json()
    names = [n["name"] for n in info["nodes"]]
    assert {"hand_r", "hand_l", "clavicle.R", "forearm.L"} <= set(names)
    left = client.post("/api/map", json={"rig": "standard", "side": "Left"}).json()
    right = client.post("/api/map", json={"rig": "standard", "side": "Right"}).json()
    assert len(left["mapping"]) == len(right["mapping"]) == 16
    assert not set(left["mapping"].values()) & set(right["mapping"].values())
    assert all(a["id"] is not None for a in left["arm"])


def test_right_only_leaves_left_hand_at_rest(client):
    clip = dict(seed_two(make=both_hands), side="Right")
    nodes, _ = targets(client.post("/api/glb", json=clip).content)
    assert nodes == {5, 6, 7}  # index1..3 of the right hand only


def test_left_only_uses_left_hand(client):
    clip = dict(seed_two(make=both_hands), side="Left")
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    nodes, doc = targets(res.content)
    assert nodes == {26, 27, 28} and doc["nodes"][26]["name"] == "index_01_l"


def test_both_hands_track_each_hand_separately(client):
    clip = dict(seed_two(make=both_hands), both=True)
    ax = client.post("/api/axes", json=clip).json()
    assert ax["both"] and set(ax["hands"]) == {"Right", "Left"}
    r, left = ax["hands"]["Right"]["frames"], ax["hands"]["Left"]["frames"]
    # the left hand curls twice as fast as the right one in this footage
    ang = lambda f: R.from_quat(f["rotations"]["index1"]).magnitude()
    assert ang(r[20]) == pytest.approx(np.radians(20), abs=0.05)
    assert ang(left[20]) == pytest.approx(np.radians(40), abs=0.05)
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    nodes, _doc = targets(res.content)
    assert nodes == {5, 6, 7, 26, 27, 28}
    report = json.loads(res.headers["x-handmotion-report"])
    assert set(report["hands"]) == {"Right", "Left"}
    assert report["checked"]["channels"] == 6


def test_both_mode_with_one_visible_hand(client):
    clip = dict(seed_two(make=lambda i: [hand("Left", 0.3, i % 60)]), both=True)
    ax = client.post("/api/axes", json=clip).json()
    assert set(ax["hands"]) == {"Left"} and "오른손" in ax["notes"][0]
    nodes, _ = targets(client.post("/api/glb", json=clip).content)
    assert nodes == {26, 27, 28}


def test_both_mode_arms_for_selected_hands_only(client):
    clip = dict(seed_two(make=lambda i: [hand("Right", 0.7, i % 60)]), both=True)
    info = client.get("/api/rigs/standard").json()
    clip.update(rig=info["id"], arm={"enabled": True})
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    nodes, doc = targets(res.content)
    names = {doc["nodes"][n]["name"] for n in nodes}
    assert (
        "forearm.L" not in names and "clavicle.L" not in names
    )  # unselected arm stays at rest


@pytest.mark.parametrize("both", [False, True])
def test_first_person_offhand_matches_preview_and_export(client, both):
    clip = dict(
        seed_two(make=lambda i: [hand("Right", 0.7, i % 60)]),
        both=both,
        arm={"enabled": True, "first_person": True},
    )
    preview = client.post("/api/stance", json={"active": ["Right"]}).json()
    axes = client.post("/api/axes", json=clip).json()
    assert len(preview["arms"]) == 2 and axes["offhand"] == preview["arms"][1]
    output = client.post("/api/glb", json=clip)
    assert output.is_success, output.text
    nodes, doc = targets(output.content)
    names = {doc["nodes"][n]["name"] for n in nodes}
    assert {"forearm.R", "forearm.L", "hand_l"} <= names
    assert "index_01_l" not in names  # offhand fingers stay in their static pose


def frame(f, hands):
    return {"frame": f, "hands": hands}


def test_pick_both_survives_flipped_labels_and_crossing():
    frames = []
    for i in range(60):
        xr, xl = (
            0.7 - i * 0.008,
            0.3 + i * 0.008,
        )  # the hands move toward each other and cross
        a, b = hand("Right", xr), hand("Left", xl)
        if 20 <= i < 40:  # MediaPipe flips both labels while they overlap
            a["side"], b["side"] = "Left", "Right"
        frames.append(frame(i, [a, b]))
    out = follow.pick_both(frames)
    for i, row in enumerate(out):
        assert row["Right"]["image"][0][0] == pytest.approx(0.7 - i * 0.008), i
        assert row["Left"]["image"][0][0] == pytest.approx(0.3 + i * 0.008), i


def test_pick_both_single_flipped_hand_keeps_its_side():
    frames = [frame(i, [hand("Right", 0.7)]) for i in range(10)]
    frames += [frame(10 + i, [hand("Left", 0.7)]) for i in range(10)]  # label flips
    out = follow.pick_both(frames)
    assert all(r["Right"] and not r["Left"] for r in out)


def test_pick_both_manual_swap_and_labels_without_history():
    frames = [frame(0, [hand("Right", 0.7), hand("Left", 0.3)])]
    assert follow.pick_both(frames)[0]["Right"]["image"][0][0] == 0.7
    assert follow.pick_both(frames, [(0, 0)])[0]["Right"]["image"][0][0] == 0.3
    twin = [frame(0, [hand("Left", 0.7, score=0.9), hand("Left", 0.3, score=0.8)])]
    row = follow.pick_both(twin)[0]
    assert row["Left"] and row["Right"] and row["Left"]["score"] == 0.9
