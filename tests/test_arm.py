"""Arm solver, wrist-position estimate and arm output, on a synthetic rig built in code."""

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation as R

from src.arm import armrig
from src.core import rig
from tools import roundtrip_report as rt
from src.api import server as s
from src.core import validate
from src.core.errors import AppError


def arm_rig(side="R", under=False):
    """Clavicle > deltoid > upper arm > forearm > end, hand branch beside the arm."""
    sign = -1 if side == "R" else 1
    nodes = []

    def add(name, parent, t=(0, 0, 0)):
        nodes.append({"name": name, "translation": list(t)})
        i = len(nodes) - 1
        if parent is not None:
            nodes[parent].setdefault("children", []).append(i)
        return i

    root = add("_rootJoint", None)
    n = [0]

    def tag(base, extra=""):
        n[0] += 1
        return f"{base}.{side}{extra}_{n[0]:02}"

    c = add(tag("clavicle"), root, (sign * 0.02, 0.93, 0.03))
    d = add(tag("deltoid"), c, (sign * 0.07, 0.01, 0))
    u = add(tag("upper_arm"), d, (sign * 0.04, -0.035, -0.02))
    f = add(tag("forearm"), u, (sign * 0.1, -0.12, 0))
    tip = (sign * 0.09, -0.085, 0.12)
    add(tag("forearm", "_end"), f, tip)
    world_tip = np.array(
        [
            sign * (0.02 + 0.07 + 0.04 + 0.1 + 0.09),
            0.93 + 0.01 - 0.035 - 0.12 - 0.085,
            0.03 - 0.02 + 0.12,
        ]
    )
    if under:
        hand = add(tag("hand"), f, tip)
    else:
        branch = add(tag("forearm", ".001"), root, tuple(world_tip))
        hand = add(tag("hand"), branch)
    for finger, x in zip(
        ("pinky", "ring", "middle", "index"), (-0.03, -0.01, 0.01, 0.03)
    ):
        parent = hand
        for k in (1, 2, 3):
            parent = add(
                tag(f"f_{finger}.0{k}"),
                parent,
                (x, 0.03, 0) if k == 1 else (0, 0.03, 0),
            )
    parent = hand
    for k in (1, 2, 3):
        parent = add(
            tag(f"thumb.0{k}"),
            parent,
            (sign * 0.03, 0.02, 0) if k == 1 else (0, 0.03, 0),
        )
    return {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": nodes}


def evaluate(r, plan, solved, node):
    """World position of `node` after applying solve() output on the rest rig."""
    q, translation = solved[0], solved[1]
    mat = np.eye(4)
    for i in r.chain(node):
        local = r.local[i].copy()
        if i in q:
            scale = np.linalg.norm(local[:3, :3], axis=0)
            local[:3, :3] = R.from_quat(q[i]).as_matrix() * scale
        if translation is not None and i == plan.branch:
            local[:3, 3] = translation
        mat = mat @ local
    return mat[:3, 3]


@pytest.mark.parametrize("side", ["R", "L"])
@pytest.mark.parametrize("under", [False, True])
def test_wrist_reaches_target_and_rest_is_unchanged(side, under):
    doc = arm_rig(side, under)
    r = rig.Rig(doc)
    m = r.auto("Right" if side == "R" else "Left")
    plan = armrig.ArmPlan(r, m, "Right" if side == "R" else "Left")
    plan.share = 0.35
    assert plan.alignment["aligned"]
    assert plan.alignment["hand_under_arm"] == under
    assert (plan.branch is None) == under
    q, t, tip, limited = plan.solve(plan.w)
    assert not limited and np.allclose(tip, plan.w)
    for node, quat in q.items():
        rest = R.from_matrix(rig.orientation(r.local[node]))
        assert (rest.inv() * R.from_quat(quat)).magnitude() < 1e-6
    rng = np.random.default_rng(1)
    for _ in range(40):
        want = plan.w + rng.uniform(-0.12, 0.12, 3)
        q, t, tip, limited = plan.solve(want)
        got = evaluate(r, plan, (q, t), m["wrist"])
        if not limited:
            assert np.linalg.norm(got - want) < 1e-6
        assert np.linalg.norm(got - tip) < 1e-6  # hand stays glued to the reached wrist
        a = evaluate(r, plan, (q, t), plan.ids["upperarm"])
        e = evaluate(r, plan, (q, t), plan.ids["forearm"])
        assert abs(np.linalg.norm(e - a) - plan.l1) < 1e-6
        assert abs(np.linalg.norm(got - e) - plan.l2) < 1e-6


def test_unreachable_target_is_limited():
    doc = arm_rig("R")
    r = rig.Rig(doc)
    plan = armrig.ArmPlan(r, r.auto("Right"), "Right")
    _q, _t, tip, limited = plan.solve(plan.w + [-5, 0, 0])
    assert limited
    assert np.linalg.norm(tip - plan.a) <= plan.reach_max + 1e-9
    _q, _t, tip, limited = plan.solve(plan.a + [0.0, 0.0, 0.0])
    assert limited and np.isfinite(tip).all()


def test_wrist_guided_pole_preserves_reach_and_bone_lengths():
    r = rig.Rig(arm_rig(under=True))
    m = r.auto()
    plan = armrig.ArmPlan(r, m, "Right")
    baseline = plan.solve(plan.w)
    guided = plan.solve(plan.w, plan.normal0)
    elbow = evaluate(r, plan, guided, plan.ids["forearm"])
    assert not np.allclose(elbow, evaluate(r, plan, baseline, plan.ids["forearm"]))
    assert np.allclose(evaluate(r, plan, guided, m["wrist"]), baseline[2])
    assert np.linalg.norm(elbow - plan.a) == pytest.approx(plan.l1)
    assert np.linalg.norm(guided[2] - elbow) == pytest.approx(plan.l2)


@pytest.mark.parametrize("side", ["Right", "Left"])
def test_first_person_reach_keeps_forearm_forward(side):
    r = rig.Rig(rig.standard())
    m = r.auto(side)
    plan = armrig.ArmPlan(r, m, side)
    for displacement in ([0, 0, 0], [0.5, -0.5, 0.5], [-0.5, 0.5, -0.5]):
        target, anchor, pole = plan.first_person_target(displacement)
        solved = plan.solve(target, anchor=anchor, pole=pole)
        shoulder, elbow, wrist = [
            evaluate(r, plan, solved, n)
            for n in (plan.ids["upperarm"], plan.ids["forearm"], m["wrist"])
        ]
        assert (wrist - shoulder) @ plan.view_forward > (plan.l1 + plan.l2) * 0.6
        assert (wrist - elbow) @ plan.view_forward > plan.l2 * 0.6
        assert np.linalg.norm(wrist - elbow) == pytest.approx(plan.l2)


@pytest.mark.parametrize("enabled, expected", [(False, 95), (True, 75)])
def test_optional_wrist_limit_updates_rotations_and_axes(enabled, expected):
    r = rig.Rig(arm_rig(under=True))
    m = r.auto()
    plan = armrig.ArmPlan(r, m, "Right")
    rotation = plan.wrist_rest * R.from_euler("x", 95, degrees=True)
    frame = {
        "time": 0.0,
        "missing": False,
        "rotations": {"wrist": rotation.as_quat().tolist()},
        "axes": {"wrist": rotation.as_matrix().T.tolist()},
    }
    armrig.track(
        plan,
        m,
        [{"time": 0.0, "position": [0, 0, 0]}],
        [frame],
        armrig.ArmOptions(correct_from_wrist=enabled),
        0,
        None,
        [],
    )
    corrected = R.from_quat(frame["rotations"]["wrist"])
    assert np.degrees((plan.wrist_rest.inv() * corrected).magnitude()) == pytest.approx(
        expected
    )
    assert np.allclose(frame["axes"]["wrist"], corrected.as_matrix().T)


def test_biped_mannequin_names_keep_finger_number_and_side():
    assert rig.names("Bip001 L Finger0_011") == ("Left", "thumb1")
    assert rig.names("Bones R Finger22_047") == ("Right", "middle3")
    assert rig.names("Bip001 R Finger2Nub_048") == ("Right", None)
    assert rig.arm_role("Bip001 L UpperArm_08") == ("Left", "upperarm")


def test_imported_arm_names_support_common_prefixes_and_suffixes():
    assert rig.arm_role("mixamorig:LeftArm") == ("Left", "upperarm")
    assert rig.arm_role("mixamorig:LeftForeArm") == ("Left", "forearm")
    assert rig.arm_role("upperarm_r") == ("Right", "upperarm")
    assert rig.arm_role("lowerarm_twist_01_r") is None


def test_first_person_idle_pose_raises_active_arm_and_lowers_offhand():
    r = rig.Rig(rig.standard())
    for side in ("Right", "Left"):
        m = r.auto(side)
        plan = armrig.ArmPlan(r, m, side)
        raise_pose = armrig.stance(plan, True)["frames"][0]
        lower_pose = armrig.stance(plan, False)["frames"][0]
        raised = evaluate(r, plan, raise_pose, m["wrist"]) - plan.a
        lowered = evaluate(r, plan, lower_pose, m["wrist"]) - plan.a
        length = plan.l1 + plan.l2
        assert raised @ plan.view_forward > 0.8 * length
        assert lowered @ plan.view_up < -0.8 * length


def test_ambiguous_forearm_choice_and_errors():
    doc = arm_rig("R")
    r = rig.Rig(doc)
    m = r.auto("Right")
    rows = {a["role"]: a for a in r.arm("Right")}
    assert rows["forearm"]["ambiguous"] and rows["forearm"]["suggested"] is not None
    branch = armrig.ArmPlan(r, m, "Right").branch
    assert (
        rows["forearm"]["suggested"] != branch
        and branch in rows["forearm"]["candidates"]
    )
    with pytest.raises(AppError) as e:
        armrig.ArmPlan(
            r, m, "Right", forearm=branch
        )  # the hand branch is not below the upper arm
    assert e.value.issue.code == "ARM_FOREARM_NOT_CHILD"
    del m["wrist"]
    with pytest.raises(AppError) as e:
        armrig.ArmPlan(r, m, "Right")
    assert e.value.issue.code == "ARM_ROLES_MISSING"


def test_mirrored_input_mirrors_the_arm():
    right, left = arm_rig("R"), arm_rig("L")
    pr, pl = rig.Rig(right), rig.Rig(left)
    a = armrig.ArmPlan(pr, pr.auto("Right"), "Right")
    b = armrig.ArmPlan(pl, pl.auto("Left"), "Left")
    a.share = b.share = 0.35
    want = np.array([0.03, 0.05, -0.04])
    tr = a.solve(a.w + want)[2]
    tl = b.solve(b.w + want * [-1, 1, 1])[2]
    assert np.allclose(tr, tl * [-1, 1, 1], atol=1e-9)


def hand(width, height, scale=1.0, shift=(0, 0)):
    """A hand of fixed metric size seen from a given distance (scale = zoom)."""
    world = np.array(
        [[0, 0, 0]] + [[(i % 5 - 2) * 0.02, 0.02 * (1 + i // 5), 0] for i in range(20)],
        float,
    )
    pixel = 4000 * scale
    img = world[:, :2] * [1, -1] * pixel / [width, height] + 0.5 + np.array(shift)
    return {
        "world": world.tolist(),
        "image": [[x, y, 0] for x, y in img],
    }


def test_position_estimate_follows_image_motion_and_depth():
    w, h = 1920, 1080
    base = np.array(armrig.estimate(hand(w, h), w, h))
    right = np.array(armrig.estimate(hand(w, h, shift=(0.1, 0)), w, h))
    assert right[0] > base[0] and abs(right[1] - base[1]) < 1e-9
    down = np.array(armrig.estimate(hand(w, h, shift=(0, 0.1)), w, h))
    assert down[1] < base[1]
    near = np.array(armrig.estimate(hand(w, h, scale=2), w, h))
    assert (
        near[2] > base[2]
    )  # a bigger hand is closer to the camera: +Z toward the camera
    assert armrig.estimate({}, w, h) is None
    assert (
        armrig.estimate({"image": [[0, 0, 0]] * 21, "world": [[0, 0, 0]] * 21}, w, h)
        is None
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


def seed_arm(client, n=60, missing=()):
    key = "c" * 64
    w, h = 1920, 1080
    times = [i / 60 for i in range(n + 1)]
    s.save(
        s.DATA / (key + ".json"),
        {"times": times[:-1], "duration": times[-1], "width": w, "height": h},
    )
    from contextlib import closing

    with closing(s.database(key)) as db, db:
        for i in range(n):
            hands = []
            if i not in missing:
                one = hand(w, h, shift=(0.15 * np.sin(i / 20), 0.05 * np.sin(i / 13)))
                one.update(side="Right", score=1)
                hands = [one]
            db.execute("INSERT INTO observations VALUES (?,?)", (i, json.dumps(hands)))
    return key


def upload(client, doc):
    res = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(doc))})
    assert res.is_success, res.text
    return res.json()


@pytest.mark.parametrize("under", [False, True])
def test_arm_output_moves_arm_and_keeps_hand_on_the_forearm_tip(client, under):
    doc = arm_rig("R", under)
    info = upload(client, doc)
    key = seed_arm(client)
    clip = {
        "video": key,
        "start": 0,
        "end": 59,
        "rig": info["id"],
        "smoothing": 0,
        "selected": ["wrist", "index1", "index2", "index3"],
        "arm": {"enabled": True, "strength": 1.0},
    }
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    report = json.loads(res.headers["x-handmotion-report"])
    assert report["arm"]["estimated"] and report["arm"]["alignment"]["aligned"]
    out, blob = validate.parse_glb(res.content)
    tracks = rt.tracks(out, blob)
    paths = {(out["nodes"][n]["name"][:8], p) for n, p in tracks}
    assert ("upper_ar", "rotation") in paths and ("clavicle", "rotation") in paths
    assert (("forearm.", "translation") in paths) == (not under)
    times = [i / 60 for i in range(60)]
    pos = rt.positions(out, blob, times)
    name = lambda start: next(k for k in pos[0] if k.startswith(start))
    wrist, tip = name("hand.R"), name("forearm.R_end")
    travel = max(np.linalg.norm(p[wrist] - pos[0][wrist]) for p in pos)
    gap = max(np.linalg.norm(p[wrist] - p[tip]) for p in pos)
    assert travel > 0.01 and gap < 1e-4
    # Arm tracking off: the old finger-only output, arm bones keep their rest pose.
    off = client.post("/api/glb", json=dict(clip, arm={"enabled": False}))
    out, blob = validate.parse_glb(off.content)
    assert not any(
        out["nodes"][n]["name"].startswith(("upper_arm", "clavicle"))
        for n, _ in rt.tracks(out, blob)
    )
    axes = client.post("/api/axes", json=dict(clip, arm={"enabled": False})).json()
    assert "arm" not in axes
    on = client.post("/api/axes", json=clip).json()
    assert len(on["arm"]["frames"]) == on["count"] and on["arm"]["estimated"]


def test_strength_zero_keeps_the_arm_still(client):
    info = upload(client, arm_rig("R"))
    key = seed_arm(client)
    clip = {
        "video": key,
        "start": 0,
        "end": 59,
        "rig": info["id"],
        "smoothing": 0,
        "selected": ["index1"],
        "arm": {"enabled": True, "strength": 0},
    }
    res = client.post("/api/glb", json=clip)
    out, blob = validate.parse_glb(res.content)
    pos = rt.positions(out, blob, [0, 0.4, 0.9])
    for p in pos[1:]:
        for k in p:
            assert np.allclose(p[k], pos[0][k], atol=1e-9)


def test_arm_gap_is_held_and_reported(client):
    info = upload(client, arm_rig("R"))
    key = seed_arm(client, missing=range(20, 40))
    clip = {
        "video": key,
        "start": 0,
        "end": 59,
        "rig": info["id"],
        "smoothing": 0,
        "selected": ["index1"],
        "arm": {"enabled": True},
        "gap_limit_ms": 80,  # the pre-2000ms default: this gap stays unbridged and is held
    }
    res = client.post("/api/glb", json=clip)
    assert res.is_success, res.text
    report = json.loads(res.headers["x-handmotion-report"])
    assert report["gaps"]["missing"] > 0 and report["gaps"]["mode"] == "hold"
    out, blob = validate.parse_glb(res.content)
    pos = rt.positions(out, blob, [i / 60 for i in range(60)])
    hand_name = next(k for k in pos[0] if k.startswith("hand.R"))
    assert np.allclose(pos[25][hand_name], pos[38][hand_name], atol=1e-6)
    rest = client.post("/api/glb", json=dict(clip, gap="rest"))
    out, blob = validate.parse_glb(rest.content)
    pos = rt.positions(out, blob, [i / 60 for i in range(60)])
    base = rig.Rig(arm_rig("R"))
    index = next(i for i, n in enumerate(base.nodes) if n["name"].startswith("hand.R"))
    assert np.allclose(pos[30][hand_name], base.world[index][:3, 3], atol=1e-6)


def test_skipped_shoulder_bones_stay_out_of_the_chain():
    doc = arm_rig("R")
    r = rig.Rig(doc)
    plan = armrig.ArmPlan(r, r.auto("Right"), "Right", skip=("clavicle", "deltoid"))
    assert plan.roles()[:2] == ["upperarm", "forearm"]
    plan.share = 0.35
    q, _t, _tip, _limited = plan.solve(plan.w + [-0.05, 0.05, 0.02])
    names = {doc["nodes"][n]["name"][:5] for n in q}
    assert "clavi" not in names and "delto" not in names
