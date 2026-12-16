"""Absolute wrist orientation: synthetic hands with a known true pose, no tracking involved.

The oracle is anatomical and independent of rig.py: a hand has a finger direction F,
a palmar normal N and a thumb side T with T = F x N for a right hand and T = N x F for
a left hand. The synthetic landmarks are built from that, rotated by a chosen true
orientation and written the way MediaPipe reports them (camera x right, y DOWN, z AWAY).
The rig must come out with the same palm in its own world. The rig is a standing body
built here (pelvis, head, two arms, hands either under the forearm or in a detached
branch) that faces +Z with its right side at -X, so the expected camera->rig matrices are
known without calling camera.py: first person diag(-1, 1, -1), third person identity.

These tests use synthetic data only. They say nothing about real footage.
"""

import json
from contextlib import closing

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation as R

from src.core import rig
from tools import roundtrip_report as rt
from src.api import server as s
from src.core import validate

W, H, FPS = 1920, 1080, 60
FIRST_PERSON = np.diag([-1.0, 1.0, -1.0])
THIRD_PERSON = np.eye(3)

F_AXIS = np.array([0.0, 1.0, 0.0])
N_AXIS = np.array([0.0, 0.0, 1.0])


def thumb_axis(side):
    return np.cross(F_AXIS, N_AXIS) if side == "Right" else np.cross(N_AXIS, F_AXIS)


# (finger-axis metres, thumb-side metres) of each MCP, wrist at the origin.
KNUCKLES = {"index": (0.09, 0.030), "middle": (0.095, 0.010), "ring": (0.09, -0.012), "pinky": (0.08, -0.032)}
SEGMENTS = (0.040, 0.025, 0.020)


def local_hand(side, curl=0.0):
    """21 landmarks in the hand's own reference pose (fingers +Y, palm normal +Z)."""
    t_axis = thumb_axis(side)
    pts = np.zeros((21, 3))

    def put(i, f, t, n=0.0):
        pts[i] = f * F_AXIS + t * t_axis + n * N_AXIS

    for j, (name, (f, t)) in enumerate(KNUCKLES.items()):
        base = 5 + 4 * j
        put(base, f, t)
        pos = pts[base].copy()
        for k, length in enumerate(SEGMENTS):
            angle = curl * (k + 1)  # every joint flexes toward the palm
            pos = pos + length * (np.cos(angle) * F_AXIS + np.sin(angle) * N_AXIS)
            pts[base + 1 + k] = pos
    put(1, 0.02, 0.025, 0.004)
    put(2, 0.05, 0.045, 0.004)
    put(3, 0.075, 0.060, 0.004)
    put(4, 0.095, 0.070, 0.004)
    return pts


def observe(side, orientation, curl=0.0, wrist_px=(0.5, 0.5), depth=1.0):
    """What MediaPipe would report for a hand in true camera orientation `orientation`."""
    cam = local_hand(side, curl) @ orientation.T
    world = cam * [1, -1, -1]
    scale = 4000.0 / depth  # pixels per metre
    img = cam[:, :2] * [1, -1] * scale / [W, H] + wrist_px
    return {
        "world": world.tolist(),
        "image": [[x, y, 0.0] for x, y in img],
        "side": side,
        "score": 1.0,
    }


def seed(client, hands, name="a"):
    """hands: one dict (or None for a missing frame) per frame."""
    key = (name * 64)[:64]
    times = [i / FPS for i in range(len(hands) + 1)]
    s.save(
        s.DATA / (key + ".json"),
        {"times": times[:-1], "duration": times[-1], "width": W, "height": H},
    )
    with closing(s.database(key)) as db, db:
        db.execute("DELETE FROM observations")
        for i, hand in enumerate(hands):
            db.execute(
                "INSERT INTO observations VALUES (?,?)",
                (i, json.dumps([] if hand is None else [hand])),
            )
    return key


def body_rig(under=True):
    """A standing body facing +Z: pelvis, head and both arms ending in a hand."""
    nodes = []

    def add(name, parent, t=(0, 0, 0)):
        nodes.append({"name": name, "translation": list(t)})
        i = len(nodes) - 1
        if parent is not None:
            nodes[parent].setdefault("children", []).append(i)
        return i

    root = add("_rootJoint", None)
    add("pelvis", root, (0, 0.95, 0))
    add("head", root, (0, 1.6, 0))
    count = [0]

    def tag(base, side, extra=""):
        count[0] += 1
        return f"{base}.{side}{extra}_{count[0]:02}"

    for side, sign in (("R", -1), ("L", 1)):
        c = add(tag("clavicle", side), root, (sign * 0.02, 1.5, 0.03))
        d = add(tag("deltoid", side), c, (sign * 0.07, 0.01, 0))
        u = add(tag("upper_arm", side), d, (sign * 0.04, -0.035, -0.02))
        f = add(tag("forearm", side), u, (sign * 0.1, -0.12, 0))
        tip = (sign * 0.09, -0.085, 0.12)
        add(tag("forearm", side, "_end"), f, tip)
        if under:
            hand = add(tag("hand", side), f, tip)
        else:
            top = np.array([sign * 0.32, 1.5 + 0.01 - 0.035 - 0.12 - 0.085, 0.13])
            hand = add(tag("hand", side), add(tag("forearm", side, ".001"), root, tuple(top)))
        for finger, x in zip(("pinky", "ring", "middle", "index"), (-0.03, -0.01, 0.01, 0.03)):
            parent = hand
            for k in (1, 2, 3):
                parent = add(
                    tag(f"f_{finger}.0{k}", side),
                    parent,
                    (sign * -x, 0.03, 0) if k == 1 else (0, 0.03, 0),
                )
        parent = hand
        for k in (1, 2, 3):
            parent = add(
                tag(f"thumb.0{k}", side),
                parent,
                (sign * 0.04, 0.02, 0) if k == 1 else (0, 0.03, 0),
            )
    return {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": nodes}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


class Posed:
    """Rendered rig: world positions per frame and the node name of every hand role."""

    def __init__(self, pos, names, report):
        self.pos, self.names, self.report = pos, names, report

    def at(self, frame, role):
        return self.pos[frame][self.names[role]]

    def palm(self, frame, side):
        f = self.at(frame, "middle1") - self.at(frame, "wrist")
        x = self.at(frame, "pinky1") - self.at(frame, "index1")
        z = np.cross(x, f)
        z /= np.linalg.norm(z)
        # z = x cross y is dorsal on a right hand and palmar on a left hand.
        n = -z if side == "Right" else z
        return f / np.linalg.norm(f), n


def render(client, hands, side, under=True, **extra):
    """Render the body rig through the API; returns Posed."""
    doc = body_rig(under)
    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(doc))})
    assert info.is_success, info.text
    r = rig.Rig(doc)
    m = r.auto(side)
    key = seed(client, hands)
    clip = {
        "rig": info.json()["id"],
        "video": key,
        "start": 0,
        "end": len(hands) - 1,
        "side": side,
        "smoothing": 0,
        "outliers": 0,
        "denoise": 0,
        "edge_hold": True,
        "arm": {"enabled": True, "first_person": False},
    }
    clip.update(extra)
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    out, blob = validate.parse_glb(res.content)
    times = [i / FPS for i in range(len(hands))]
    names = {role: out["nodes"][i]["name"] for role, i in m.items()}
    return Posed(rt.positions(out, blob, times), names, json.loads(res.headers["x-handmotion-report"]))


def finger_axis(side):
    """Wrist to middle knuckle in the reference pose: the direction the rig's palm frame follows."""
    v = local_hand(side)[9]
    return v / np.linalg.norm(v)


def angle(a, b):
    return np.degrees(np.arccos(np.clip(a @ b / np.linalg.norm(a) / np.linalg.norm(b), -1, 1)))


def sweep():
    """Canonical looks (palm to/away from the camera, back up/down/sideways) plus random ones."""
    named = {
        "palm to camera, fingers up": R.identity(),
        "palm away, fingers up": R.from_euler("y", 180, degrees=True),
        "palm down, fingers away": R.from_euler("x", -90, degrees=True),
        "palm up, fingers away": R.from_euler("x", 90, degrees=True),
        "back down (palm up) tilted 25": R.from_euler("zx", [25, 115], degrees=True),
        "palm sideways, fingers up": R.from_euler("y", 90, degrees=True),
        "fingers down": R.from_euler("z", 180, degrees=True),
        "full roll 270 about fingers": R.from_euler("y", 270, degrees=True),
    }
    rng = np.random.default_rng(7)
    for i in range(16):
        named[f"random {i}"] = R.from_matrix(R.random(random_state=rng).as_matrix())
    return named


SIDES = ["Right", "Left"]
VIEWS = [("third_person", THIRD_PERSON), ("first_person", FIRST_PERSON)]
OFF = {"enabled": False}


@pytest.mark.parametrize("under", [True, False])
@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("view, matrix", VIEWS)
def test_palm_orientation_matches_true_pose_in_every_look(client, side, view, matrix, under):
    looks = sweep()
    hands = [
        observe(side, rot.as_matrix(), wrist_px=(0.5 + 0.1 * np.sin(i), 0.5 + 0.05 * np.cos(i)))
        for i, rot in enumerate(looks.values())
    ]
    # The arm tracks the moving wrist too (the forearm swings); the palm must not care.
    out = render(
        client, hands, side, under, view=view, arm={"enabled": True, "first_person": view == "first_person"}
    )
    for i, (label, rot) in enumerate(looks.items()):
        f, n = out.palm(i, side)
        assert angle(f, matrix @ rot.apply(finger_axis(side))) < 2, f"{side} {view} {label}: fingers"
        assert angle(n, matrix @ rot.apply(N_AXIS)) < 2, f"{side} {view} {label}: palm side"


@pytest.mark.parametrize("side", SIDES)
def test_first_frame_keeps_the_observed_orientation(client, side):
    back_down = R.from_euler("x", 115, degrees=True)  # palm up / back toward the floor
    hands = [observe(side, back_down.as_matrix())] * 4
    out = render(client, hands, side, view="third_person", arm=OFF)
    f, n = out.palm(0, side)
    assert angle(n, THIRD_PERSON @ back_down.apply(N_AXIS)) < 2
    assert angle(f, THIRD_PERSON @ back_down.apply(finger_axis(side))) < 2
    # The old output starts at the rig's rest pose whatever the hand does at frame 0.
    rel = render(client, hands, side, orientation="relative", arm=OFF)
    assert angle(rel.palm(0, side)[1], THIRD_PERSON @ back_down.apply(N_AXIS)) > 20
    assert angle(rel.palm(0, side)[1], rel.palm(3, side)[1]) < 1e-3


@pytest.mark.parametrize("side", SIDES)
def test_finger_curl_is_preserved_whatever_the_wrist_does(client, side):
    looks = list(sweep().items())[:8]
    curls = [0.0, 0.4, 0.8, 0.2, 0.6, 0.0, 0.9, 0.3]
    hands = [observe(side, rot.as_matrix(), curl=c) for (_, rot), c in zip(looks, curls)]
    out = render(client, hands, side, view="third_person", arm=OFF)
    for i, c in enumerate(curls):
        a, b, d = (out.at(i, f"index{k}") for k in (1, 2, 3))
        bend = angle(b - a, d - b)
        assert bend == pytest.approx(np.degrees(c), abs=3), f"{looks[i][0]} curl {c}"


@pytest.mark.parametrize("side", SIDES)
def test_camera_roll_and_pitch_turn_the_hand_about_the_camera_axes(client, side):
    rot = R.from_euler("zx", [20, 70], degrees=True)
    hands = [observe(side, rot.as_matrix())] * 2
    for roll, pitch in ((-35, 0), (0, 0), (50, 0), (0, 20), (15, -30)):
        out = render(client, hands, side, view="third_person", roll=roll, pitch=pitch, arm=OFF)
        tilt = (R.from_euler("z", roll, degrees=True) * R.from_euler("x", pitch, degrees=True)).as_matrix()
        f, n = out.palm(0, side)
        assert angle(n, tilt @ rot.apply(N_AXIS)) < 2, (roll, pitch)
        assert angle(f, tilt @ rot.apply(finger_axis(side))) < 2, (roll, pitch)


def test_occlusion_holds_then_reappearance_returns_to_the_observed_pose(client):
    side = "Right"
    first = R.from_euler("x", 100, degrees=True)
    second = R.from_euler("zx", [40, -60], degrees=True)
    a, b = observe(side, first.as_matrix()), observe(side, second.as_matrix())
    out = render(
        client, [a] * 5 + [None] * 12 + [b] * 5, side,
        view="third_person", gap="hold", gap_limit_ms=80, arm=OFF,
    )
    for i in range(5, 17):  # held, never snapped back to the rest pose
        assert angle(out.palm(i, side)[1], first.apply(N_AXIS)) < 2
    assert angle(out.palm(17, side)[1], second.apply(N_AXIS)) < 2
    assert out.report["gaps"]["missing"] == 12
    # A hand missing at the very start takes the first detected pose.
    out = render(
        client, [None] * 3 + [a] * 4, side, view="third_person", gap="hold", gap_limit_ms=80, arm=OFF
    )
    assert angle(out.palm(0, side)[1], first.apply(N_AXIS)) < 2


def test_wrong_label_is_mirrored_and_matches_the_flipped_picture(client):
    """A left-hand shape on a right rig equals the same shape flipped and labelled right."""
    rot = R.from_euler("zx", [10, 80], degrees=True)
    left = [observe("Left", rot.as_matrix(), curl=0.3)] * 3
    auto = render(client, left, "Right", view="third_person", arm=OFF)
    assert any("반전" in w for w in auto.report["warnings"])
    flipped = [
        dict(h, side="Right", world=rig.mirror_points(h["world"]), image=[[1 - x, y, z] for x, y, z in h["image"]])
        for h in left
    ]
    ref = render(client, flipped, "Right", view="third_person", mirror="off", arm=OFF)
    for name in auto.pos[0]:
        assert np.allclose(auto.pos[0][name], ref.pos[0][name], atol=1e-6), name
    # Explicitly off: no flip, the palm comes out on the other side of the hand.
    off = render(client, left, "Right", view="third_person", mirror="off", arm=OFF)
    assert angle(off.palm(0, "Right")[1], auto.palm(0, "Right")[1]) > 10


def test_matching_label_is_never_mirrored(client):
    rot = R.from_euler("zx", [10, 80], degrees=True)
    out = render(client, [observe("Right", rot.as_matrix())] * 2, "Right", view="third_person", arm=OFF)
    assert not any("반전" in w for w in out.report["warnings"])


@pytest.mark.parametrize("under", [True, False])
def test_arm_motion_does_not_change_the_palm_orientation(client, under):
    """The forearm swings with the hand position; the palm stays on the observed orientation."""
    rot = R.from_euler("zx", [30, 75], degrees=True)
    n = 12
    hands = [
        observe("Right", rot.as_matrix(), wrist_px=(0.3 + 0.4 * i / n, 0.4 + 0.2 * np.sin(i / 2)), depth=1.0 + 0.05 * i)
        for i in range(n)
    ]
    for view, matrix in VIEWS:
        out = render(client, hands, "Right", under, view=view, arm={"enabled": True, "first_person": True})
        wrist = [out.at(i, "wrist") for i in range(n)]
        assert max(np.linalg.norm(w - wrist[0]) for w in wrist) > 0.02  # the arm really moved
        for i in range(n):
            assert angle(out.palm(i, "Right")[1], matrix @ rot.apply(N_AXIS)) < 2


def test_rig_without_knuckle_bones_falls_back_to_relative_wrist():
    r = rig.Rig(body_rig())
    m = r.auto("Right")
    only = {k: v for k, v in m.items() if k not in ("index1", "pinky1")}
    solver = rig.Solver(r, only, ["wrist"], observe("Right", np.eye(3))["world"], FIRST_PERSON)
    assert not solver.absolute
