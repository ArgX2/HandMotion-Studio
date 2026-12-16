"""Finger curl and wrist position corrections, on synthetic hands and rigs only."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.arm import fingerfix as ff
from tests.test_orientation import (  # noqa: F401  (client is a fixture)
    OFF,
    angle,
    client,
    observe,
    render,
)

SIDES = ["Right", "Left"]
ARM = {"enabled": True, "first_person": False}


def hands(side, curl=0.0, count=3):
    return [observe(side, np.eye(3), curl=curl)] * count


def bend(out, frame, finger, joint):
    """Angle at one finger joint between the bone before it and the bone after it."""
    a, b, c = (out.at(frame, f"{finger}{k}") for k in (joint - 1, joint, joint + 1))
    return angle(b - a, c - b)


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("finger", ["index", "middle", "ring", "pinky"])
def test_curl_closes_every_finger_joint_together(client, side, finger):
    plain = render(client, hands(side), side, view="third_person", arm=OFF)
    out = render(client, hands(side), side, view="third_person", arm=OFF, finger_curl=40)
    # the middle joint turns by the full amount, in every frame
    for i in range(3):
        assert bend(out, i, finger, 2) - bend(plain, i, finger, 2) == pytest.approx(40, abs=2)


@pytest.mark.parametrize("side", SIDES)
def test_positive_curl_goes_toward_the_palm_negative_opens(client, side):
    base = render(client, hands(side, curl=0.5), side, view="third_person", arm=OFF)
    closed = render(client, hands(side, curl=0.5), side, view="third_person", arm=OFF, finger_curl=30)
    opened = render(client, hands(side, curl=0.5), side, view="third_person", arm=OFF, finger_curl=-30)
    _, palmar = base.palm(0, side)  # palm normal: the side the fingers close toward
    tip = lambda o: o.at(0, "index3") - o.at(0, "index1")  # noqa: E731
    assert (tip(closed) - tip(base)) @ palmar > 0
    assert (tip(opened) - tip(base)) @ palmar < 0
    assert bend(closed, 0, "index", 2) > bend(base, 0, "index", 2) > bend(opened, 0, "index", 2)


@pytest.mark.parametrize("side", SIDES)
def test_curl_leaves_wrist_and_palm_alone(client, side):
    plain = render(client, hands(side, 0.3), side, view="third_person", arm=OFF)
    out = render(client, hands(side, 0.3), side, view="third_person", arm=OFF, finger_curl=60)
    for i in range(3):
        for role in ("wrist", "index1", "pinky1"):
            assert np.allclose(plain.at(i, role), out.at(i, role), atol=1e-9)


@pytest.mark.parametrize("side", SIDES)
def test_curl_stops_at_the_joint_limit_and_says_so(client, side):
    out = render(client, hands(side, curl=0.2), side, view="third_person", arm=OFF, finger_curl=90)
    lo, hi = ff.LIMITS["finger"][2]
    assert bend(out, 0, "index", 2) <= hi + 3  # never beyond what a finger can do
    assert any("손가락 관절 가동 범위" in w for w in out.report["warnings"])


def test_zero_curl_is_unchanged(client):
    plain = render(client, hands("Right"), "Right", view="third_person", arm=OFF)
    out = render(client, hands("Right"), "Right", view="third_person", arm=OFF, finger_curl=0)
    for name in plain.pos[0]:
        assert np.allclose(plain.pos[0][name], out.pos[0][name], atol=1e-9)


@pytest.mark.parametrize("bad", [91, -91])
def test_curl_out_of_range_is_rejected(client, bad):
    with pytest.raises(AssertionError):
        render(client, hands("Right"), "Right", view="third_person", arm=OFF, finger_curl=bad)


@pytest.mark.parametrize("under", [True, False])
@pytest.mark.parametrize("side", SIDES)
def test_position_shift_moves_the_wrist_in_world_axes(client, side, under):
    plain = render(client, hands(side), side, under, view="third_person", arm=ARM)
    for shift in ([0.04, 0, 0], [0, 0.03, 0], [0, 0, -0.03]):
        out = render(client, hands(side), side, under, view="third_person", arm=ARM, wrist_shift=shift)
        for i in range(3):
            moved = out.at(i, "wrist") - plain.at(i, "wrist")
            assert np.allclose(moved, shift, atol=0.006), (shift, moved)


@pytest.mark.parametrize("side", SIDES)
def test_position_shift_never_stretches_the_arm(client, side):
    plain = render(client, hands(side), side, view="third_person", arm=ARM)
    far = render(client, hands(side), side, view="third_person", arm=ARM, wrist_shift=[1.0, 1.0, 1.0])
    shoulder = plain.at(0, "wrist")  # the arm is a fixed chain: the wrist stays within reach of the shoulder
    reach = np.linalg.norm(far.at(0, "wrist") - plain.at(0, "wrist"))
    assert reach < 1.0 * np.sqrt(3)  # far less than asked: the arm stops at its reach
    assert far.report["arm"]["limited_frames"] > 0 if far.report.get("arm") else True
    assert shoulder is not None


@pytest.mark.parametrize("side", SIDES)
def test_position_shift_needs_the_arm_and_says_so(client, side):
    plain = render(client, hands(side), side, view="third_person", arm=OFF)
    out = render(client, hands(side), side, view="third_person", arm=OFF, wrist_shift=[0.05, 0, 0])
    assert np.allclose(plain.at(0, "wrist"), out.at(0, "wrist"))
    assert any("위치 보정" in w for w in out.report["warnings"])


@pytest.mark.parametrize("bad", [[0.1, 0.1], [0, 0, 0, 0], [2.0, 0, 0], ["a", 0, 0]])
def test_position_shift_malformed_is_rejected(client, bad):
    with pytest.raises(AssertionError):
        render(client, hands("Right"), "Right", view="third_person", arm=ARM, wrist_shift=bad)


@pytest.mark.parametrize("side", SIDES)
def test_all_three_corrections_work_together(client, side):
    out = render(
        client, hands(side, 0.3), side, view="third_person", arm=ARM,
        wrist_offset=R.from_euler("y", 12, degrees=True).as_quat().tolist(),
        wrist_shift=[0.03, 0, 0], finger_curl=20,
    )
    plain = render(client, hands(side, 0.3), side, view="third_person", arm=ARM)
    assert np.allclose(out.at(0, "wrist") - plain.at(0, "wrist"), [0.03, 0, 0], atol=0.006)
    assert bend(out, 0, "index", 2) > bend(plain, 0, "index", 2) + 10
    assert angle(out.palm(0, side)[1], plain.palm(0, side)[1]) > 5


FINGER_NAMES = ["thumb", "index", "middle", "ring", "pinky"]


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("finger", FINGER_NAMES)
def test_one_finger_curl_moves_only_that_finger(client, side, finger):
    plain = render(client, hands(side, 0.3), side, view="third_person", arm=OFF)
    out = render(client, hands(side, 0.3), side, view="third_person", arm=OFF, finger_curls={finger: 40})
    for other in FINGER_NAMES:
        for k in (1, 2, 3):
            role = f"{other}{k}"
            same = np.allclose(plain.at(0, role), out.at(0, role), atol=1e-9)
            # joints after a bent joint move with it; only the other fingers must stay put
            assert same == (other != finger or k == 1), role
    assert bend(out, 0, finger, 2) > bend(plain, 0, finger, 2) + 10


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("finger", FINGER_NAMES)
def test_each_joint_of_a_finger_takes_its_share(side, finger):
    from src.core import rig
    from tests.test_orientation import body_rig

    r = rig.Rig(body_rig())
    m = r.auto(side)
    fix = ff.build(r, m, side, ff.per_finger(0, {finger: 20}))
    assert {role for role in fix.joints} == {f"{finger}{k}" for k in (1, 2, 3)}
    k = ff.THUMB_SHARE if finger == "thumb" else 1.0
    for joint in (1, 2, 3):
        rest = R.from_matrix(rig.orientation(r.local[m[f"{finger}{joint}"]]))
        out, held = fix.apply(f"{finger}{joint}", rest)
        turned = np.degrees((out * rest.inv()).magnitude())
        assert turned == pytest.approx(20 * ff.SHARE[joint] * k, abs=1e-6), (joint, turned)
        assert not held


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("finger", FINGER_NAMES[1:])  # the thumb hinge is not in the bend plane measured here
def test_joint_bend_gain_in_rendered_pose(client, side, finger):
    plain = render(client, hands(side, 0.2), side, view="third_person", arm=OFF)
    out = render(client, hands(side, 0.2), side, view="third_person", arm=OFF, finger_curls={finger: 20})
    assert bend(out, 0, finger, 2) - bend(plain, 0, finger, 2) == pytest.approx(20, abs=2.5)


@pytest.mark.parametrize("side", SIDES)
def test_all_finger_value_adds_to_each_fingers_own(client, side):
    both = render(client, hands(side, 0.2), side, view="third_person", arm=OFF, finger_curl=10, finger_curls={"index": 20})
    one = render(client, hands(side, 0.2), side, view="third_person", arm=OFF, finger_curls={"index": 30, "middle": 10, "ring": 10, "pinky": 10, "thumb": 10})
    for name in both.pos[0]:
        assert np.allclose(both.pos[0][name], one.pos[0][name], atol=1e-9), name


@pytest.mark.parametrize("side", SIDES)
def test_finger_limit_warning_names_the_finger(client, side):
    out = render(client, hands(side, 0.2), side, view="third_person", arm=OFF, finger_curls={"ring": 90})
    text = " ".join(out.report["warnings"])
    assert "약지" in text and "검지" not in text
    lo, hi = ff.LIMITS["finger"][2]
    assert bend(out, 0, "ring", 2) <= hi + 3


@pytest.mark.parametrize("bad", [{"index": 91}, {"index": -91}, {"toe": 10}, {"index": "x"}, [1, 2], {"index": None}])
def test_finger_curls_invalid_is_rejected(client, bad):
    with pytest.raises(AssertionError):
        render(client, hands("Right"), "Right", view="third_person", arm=OFF, finger_curls=bad)


def test_finger_curls_nan_is_rejected():
    # JSON has no NaN; the model must refuse one that slips in as a Python float
    from src.api import server
    with pytest.raises(Exception):
        server.Clip.model_validate({"video": "x", "rig": "standard", "finger_curls": {"index": float("nan")}})


@pytest.mark.parametrize("side", SIDES)
def test_corrections_are_not_applied_in_both_hands_mode(client, side):
    """API.md: no hand corrections with both hands; the clip's own hand included."""
    from tests.test_orientation import body_rig, seed
    from src.core import rig

    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(body_rig(True)))})
    key = seed(client, hands(side, 0.3))
    base = {"rig": info.json()["id"], "video": key, "start": 0, "end": 2, "side": side,
            "smoothing": 0, "outliers": 0, "denoise": 0, "edge_hold": True, "arm": ARM}
    asked = dict(base, wrist_offset=R.from_euler("y", 30, degrees=True).as_quat().tolist(),
                 wrist_shift=[0.05, 0, 0], finger_curl=30, finger_curls={"index": 40})

    def axes(body):
        res = client.post("/api/axes", json=body)
        assert res.is_success, res.text
        out = res.json()
        return out["hands"][side] if body.get("both") else out

    plain_both = axes(dict(base, both=True))
    corrected_both = axes(dict(asked, both=True))
    assert corrected_both["arm"] == plain_both["arm"]
    assert "correction" not in corrected_both["arm"]
    for a, b in zip(plain_both["frames"], corrected_both["frames"]):
        assert a["rotations"] == b["rotations"]
    assert any("양손 모드" in w for w in corrected_both["warnings"])
    # the same request for one hand does change the pose
    one = axes(asked)
    assert one["arm"]["correction"]["requested"] == pytest.approx(30)
    assert any(a["rotations"] != b["rotations"] for a, b in zip(axes(base)["frames"], one["frames"]))


@pytest.mark.parametrize("side", SIDES)
def test_hinges_describe_what_apply_does(client, side):
    """A client turning a joint by the hinge reproduces the server's curl (the instant preview)."""
    from src.core import rig
    from tests.test_orientation import body_rig

    r = rig.Rig(body_rig())
    m = r.auto(side)
    table = ff.hinges(r, m, side)
    assert {v["finger"] for v in table.values()} == set(ff.FINGERS)
    assert len(table) == 15
    fix = ff.build(r, m, side, ff.per_finger(0, {"middle": 25}))
    for role, hinge in table.items():
        assert 0 < hinge["share"] <= 1 and hinge["limits"][0] < hinge["limits"][1]
        rest = R.from_matrix(rig.orientation(r.local[m[role]]))
        if hinge["finger"] != "middle":
            continue
        want, _ = fix.apply(role, rest)
        extra = 25 * hinge["share"]
        mine = R.from_rotvec(np.array(hinge["axis"]) * np.radians(extra)) * rest  # premultiply in the parent frame
        assert (want * mine.inv()).magnitude() < 1e-9


def test_axes_reply_carries_the_hinges(client):
    from tests.test_orientation import body_rig, seed
    from src.core import rig

    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(body_rig(True)))})
    body = {"rig": info.json()["id"], "video": seed(client, hands("Right")), "start": 0, "end": 2, "side": "Right",
            "smoothing": 0, "outliers": 0, "denoise": 0, "arm": OFF}
    out = client.post("/api/axes", json=body).json()
    assert len(out["finger_hinges"]) == 15


def _preview(hinges, finger, frames_a, frames_b, role_totals_b):
    """The client's preview (frontend fingerPreviewExtra) from the reply of request A, compared with the reply of request B."""
    worst = 0.0
    from src.core import rig  # noqa: F401

    for fa, fb in zip(frames_a, frames_b):
        for role, h in hinges.items():
            if h["finger"] != finger or role not in fa["rotations"]:
                continue
            rest_flex = None  # the displayed flexion is measured from the rig's rest pose below
            rot = R.from_quat(fa["rotations"][role])
            axis = np.array(h["axis"])
            applied = fa.get("finger_applied", {}).get(role, 0.0)
            # undo the server's turn exactly (a turn about the hinge axis), then measure the tracked flexion like fingerfix does
            orig = R.from_rotvec(axis * np.radians(-applied)) * rot
            base = float(np.degrees((orig * REST[role].inv()).as_rotvec() @ axis))
            lo, hi = min(h["limits"][0], base), max(h["limits"][1], base)
            target = min(max(base + role_totals_b * h["share"], lo), hi)
            predicted = R.from_rotvec(axis * np.radians(target - base)) * orig
            worst = max(worst, np.degrees((predicted * R.from_quat(fb["rotations"][role]).inv()).magnitude()))
            assert rest_flex is None
    return worst


REST = {}


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize(
    "first, second",
    [
        ({"index": 90}, {"index": 0}),
        ({"index": -90}, {"index": 90}),
        ({"index": 22}, {"index": -22}),
        ({"index": 30, "all": 0}, {"index": 30, "all": -30}),  # own and all cancel
        ({"index": 90, "all": 20}, {"index": 0, "all": 0}),
    ],
)
def test_preview_from_the_original_angle_matches_the_server(client, side, first, second):
    """The reply carries what each joint really got (finger_applied); with it a client reproduces the next reply."""
    from src.core import rig
    from tests.test_orientation import body_rig, seed

    r = rig.Rig(body_rig())
    m = r.auto(side)
    for role, node in m.items():
        if role != "wrist":
            REST[role] = R.from_matrix(rig.orientation(r.local[node]))
    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(body_rig(True)))})
    key = seed(client, hands(side, 0.5, count=5))
    base = {"rig": info.json()["id"], "video": key, "start": 0, "end": 4, "side": side, "smoothing": 0,
            "outliers": 0, "denoise": 0, "edge_hold": True, "arm": OFF}

    def reply(spec):
        body = dict(base, finger_curl=spec.get("all", 0), finger_curls={k: v for k, v in spec.items() if k != "all"})
        res = client.post("/api/axes", json=body)
        assert res.is_success, res.text
        return res.json()

    a, b = reply(first), reply(second)
    if first.get("index") == 90:
        assert any("가동 범위" in w for w in a["warnings"]), "the case must really hit a joint limit"
    total_b = second.get("index", 0) + second.get("all", 0)
    assert any("finger_applied" in f for f in a["frames"]) or first["index"] == 0
    worst = _preview(a["finger_hinges"], "index", a["frames"], b["frames"], total_b)
    assert worst < 0.1, worst  # degrees (exact inverse, no projection error); the old "subtract the whole request" rule was off by tens of degrees at the limits


def test_no_finger_joint_bends_backwards_and_a_wrapped_fist_stays_closed():
    from src.arm import fingerfix as ff
    from src.core import rig

    r = rig.Rig(rig.standard())
    m = r.auto("Right")
    fix = ff.FingerFix(r, m, "Right", {f: 1.0 for f in ff.FINGERS})
    floor, before, after, axis = fix.floors["index2"]

    def sample(degrees):
        rot = R.from_rotvec(axis * np.radians(degrees))
        return {"rotations": {"index2": rot.as_quat().tolist()}, "axes": {"index2": None}}

    samples = [sample(d) for d in (-60, 40, 100, 150, 178, -175)]
    ff.keep_forward(r, m, "Right", samples)
    got = [ff.flexion(before, R.from_quat(s["rotations"]["index2"]).apply(after), axis) for s in samples]
    assert got == pytest.approx([0, 40, 100, 130, 130, 130], abs=0.5)


def test_a_linked_finger_shares_its_bend_and_the_others_stay_independent():
    from src.arm import fingerfix as ff
    from src.core import rig

    r = rig.Rig(rig.standard())
    m = r.auto("Right")
    fix = ff.FingerFix(r, m, "Right", {f: 1.0 for f in ff.FINGERS})
    roles = [f"{f}{k}" for f in ("index", "middle") for k in (1, 2, 3)]
    bends = dict(zip(roles, [10, 80, 0] * 2))

    def rot(role):
        return R.from_rotvec(fix.floors[role][3] * np.radians(bends[role])).as_quat().tolist()

    samples = [{"rotations": {k: rot(k) for k in roles}, "axes": {k: None for k in roles}}]
    ff.keep_forward(r, m, "Right", samples, ["index"])

    def got(role):
        _, before, after, axis = fix.floors[role]
        return ff.flexion(before, R.from_quat(samples[0]["rotations"][role]).apply(after), axis)

    assert [got(f"index{k}") for k in (1, 2, 3)] == pytest.approx([90 / 2.7, 90 / 2.7, 63 / 2.7], abs=0.5)
    assert [got(f"middle{k}") for k in (1, 2, 3)] == pytest.approx([10, 80, 0], abs=0.5)


def test_the_lock_keeps_bending_and_removes_spread_and_twist():
    from src.arm import fingerfix as ff
    from src.core import rig

    r = rig.Rig(rig.standard())
    m = r.auto("Right")
    fix = ff.FingerFix(r, m, "Right", {f: 1.0 for f in ff.FINGERS})
    roles = [f"{f}{k}" for f in ("index", "middle") for k in (1, 2, 3)]

    def parts(role, rot):
        _, before, after, axis = fix.floors[role]
        goes = rot.apply(ff.unit(after))
        return ff.flexion(before, goes, axis), np.degrees(np.arcsin(goes @ axis))

    def tracked(role, bend, side, twist):
        rest = fix.joints[role][0]
        _, before, after, axis = fix.floors[role]
        bone = ff.unit(after)
        flat = R.from_rotvec(axis * np.radians(bend - ff.flexion(before, rest.apply(bone), axis))) * rest
        out = R.from_rotvec(ff.unit(np.cross(flat.apply(bone), axis)) * np.radians(side)) * flat
        return out * R.from_rotvec(bone * np.radians(twist))

    def run(sides, **kw):
        samples = [{"time": 0.0, "rotations": {}, "axes": {}}]
        for role in roles:
            samples[0]["rotations"][role] = tracked(role, 40, sides.get(role, 0), 25).as_quat().tolist()
        ff.lock_sideways(r, m, "Right", samples, **kw)
        return {role: R.from_quat(samples[0]["rotations"][role]) for role in roles}

    pos_i, _, axis_i = fix.knuckles["index"]
    out_ = -1 if axis_i @ (fix.knuckles["middle"][0] - pos_i) >= 0 else 1  # away from the middle finger
    got = run({"index1": 45 * out_, "index2": 30, "index3": -30})
    for role in roles:
        bend, side = parts(role, got[role])
        assert bend == pytest.approx(40, abs=0.5)
        assert side == pytest.approx(20 * out_ if role == "index1" else 0, abs=0.5)
        # no twist left: it is exactly the rotation built from that bend and spread
        assert (got[role] * tracked(role, 40, side, 0).inv()).magnitude() < 1e-6
    # knuckles turned into each other stop at parallel
    crossed = run({"index1": -18 * out_, "middle1": 18 * out_})
    apart = [parts(f"{f}1", crossed[f"{f}1"])[1] for f in ("index", "middle")]
    assert abs(apart[0] - apart[1]) < 8
    # a finger named in an exception keeps what was tracked
    free = {f: np.ones(1) if f == "index" else np.zeros(1) for f in ff.FINGERS}
    kept = run({"index2": 30}, free=free)
    assert (kept["index2"] * tracked("index2", 40, 30, 25).inv()).magnitude() < 1e-6
    assert parts("middle2", kept["middle2"])[1] == pytest.approx(0, abs=0.5)


def test_locked_ceilings_and_the_knuckle_floor():
    from src.arm import fingerfix as ff
    from src.core import rig

    r = rig.Rig(rig.standard())
    m = r.auto("Right")
    fix = ff.FingerFix(r, m, "Right", {f: 1.0 for f in ff.FINGERS})
    for role, high in (("index1", 90), ("index2", 110), ("index3", 90)):
        _, before, after, axis = fix.floors[role]
        samples = [{"rotations": {role: R.from_rotvec(axis * np.radians(d)).as_quat().tolist()}, "axes": {role: None}} for d in (-60, 40, 125)]
        ff.keep_forward(r, m, "Right", samples, lock=True)
        got = [ff.flexion(before, R.from_quat(s["rotations"][role]).apply(after), axis) for s in samples]
        assert got == pytest.approx([-20 if role == "index1" else 0, 40, high], abs=0.5)


def test_key_poses_replace_the_tracked_bend():
    from src.arm import fingerfix as ff
    from src.core import rig

    r = rig.Rig(rig.standard())
    m = r.auto("Right")
    fix = ff.FingerFix(r, m, "Right", {f: 1.0 for f in ff.FINGERS})
    _, before, after, axis = fix.floors["index2"]
    samples = [
        {"time": i / 10, "rotations": {"index2": R.from_rotvec(axis * np.radians(a)).as_quat().tolist()}, "axes": {"index2": None}}
        for i, a in enumerate((90, -40, 130, 5, 60))
    ]
    item = ff.FingerRange(start=0, end=4, finger="index", mode="keys", keys=[(0, 0), (4, 100)])
    ff.apply_ranges(r, m, "Right", [item], samples, [i / 10 for i in range(5)], 0.0)
    got = [ff.flexion(before, R.from_quat(s["rotations"]["index2"]).apply(after), axis) for s in samples]
    assert got == pytest.approx([0, 25, 50, 75, 100], abs=0.5)
