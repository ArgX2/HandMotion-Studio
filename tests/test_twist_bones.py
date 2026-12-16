"""Skin-helper rotations, with a deliberately non-identity local bind pose."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.arm import armrig
from src.core import rig
from tools import roundtrip_report
from src.arm import wristfix
from tests.test_arm import client, evaluate, seed_arm, upload  # noqa: F401
from tests.test_orientation import body_rig


def helpers(side):
    doc = body_rig()
    r = rig.Rig(doc)
    plan = armrig.ArmPlan(r, r.auto(side), side)
    nodes = doc["nodes"]
    ids = []
    for role, end in (("upperarm", plan.ids["forearm"]), ("lowerarm", plan.wrist)):
        parent = r.parents[end]
        for i, t in enumerate((0.33, 0.67)):
            ids.append(len(nodes))
            nodes[parent]["children"].append(len(nodes))
            nodes.append({
                "name": f"{role}_twist_0{i+1}_{side[0].lower()}",
                "translation": (r.local[end][:3, 3] * t).tolist(),
                "rotation": R.from_euler("x", 42, degrees=True).as_quat().tolist(),
            })
    return doc, ids


@pytest.mark.parametrize("side", ["Left", "Right"])
def test_fraction_of_absolute_roll_across_wrap(side):
    doc, ids = helpers(side)
    r = rig.Rig(doc)
    m = r.auto(side)
    plan = armrig.ArmPlan(r, m, side)
    segments = plan.twist_segments(m)
    assert len(segments) == 2
    assert not set(ids).intersection(m.values())
    for segment, expected in zip(segments, (ids[:2], ids[2:])):
        axis = armrig.unit(r.local[segment.end][:3, 3])
        perpendicular = armrig.unit(np.cross(axis, [1, 0, 0]))
        for degrees in (90, 179, -179):
            swing = R.from_rotvec(0.45 * perpendicular)
            roll = R.from_rotvec(axis * degrees, degrees=True)
            q = {}
            segment.apply(q, swing * roll * segment.end_rest)
            assert set(q) == set(expected)
            for node, t in zip(expected, (0.33, 0.67)):
                rest = R.from_quat(doc["nodes"][node]["rotation"])
                extra = R.from_quat(q[node]) * rest.inv()
                angle = 181 if degrees == -179 else degrees
                assert np.allclose(extra.as_rotvec(degrees=True), axis * t * angle)


@pytest.mark.parametrize("side", ["Left", "Right"])
def test_neutral_twist_keeps_hand_and_limits_wrist_share(side):
    doc, ids = helpers(side)
    r = rig.Rig(doc)
    m = r.auto(side)
    p = armrig.ArmPlan(r, m, side)
    axis = armrig.unit(p.w - p.e)
    fix = wristfix.WristFix(r, m, R.from_rotvec(axis * 90, degrees=True))
    neutral = fix.rotation([fix.twist_centre, 0, 0])
    rows = [dict(time=i/60, absolute=True, position=[0.004*np.sin(i/6), 0, 0]) for i in range(30)]
    frames = [dict(time=row["time"], missing=False, axes={},
                   rotations={"wrist": neutral.as_quat().tolist()}) for row in rows]
    result = armrig.track(p, m, rows, frames, armrig.ArmOptions(enabled=True),
                          0, None, [], wrist_fix=fix)
    assert result["correction"]["limited"] == 0
    assert result["correction"]["joints"]["wrist"]["max"] < 25
    assert result["correction"]["displacement_mm"]["max"] <= 45 + 1e-7
    for frame, pair in zip(frames, result["frames"]):
        local = R.from_quat(frame["rotations"]["wrist"])
        added = (fix.angles(local)[0] - fix.twist_centre + 180) % 360 - 180
        assert abs(added) <= wristfix.WRIST_TWIST_TARGET
        goal = fix.delta * fix.rest_parent * neutral
        assert (goal.inv() * p.parent_world(pair[0]) * local).magnitude() < 1e-7
        a, e, w = [evaluate(r, p, pair, n) for n in (p.ids["upperarm"], p.ids["forearm"], p.wrist)]
        assert np.linalg.norm(e-a) == pytest.approx(p.l1, abs=1e-10)
        assert np.linalg.norm(w-e) == pytest.approx(p.l2, abs=1e-10)
    for node in ids:
        q = R.from_quat([pair[0][node] for pair in result["frames"]])
        assert (q[1:] * q[:-1].inv()).magnitude().max() < np.radians(4)


def test_preview_axes_and_glb_emit_only_active_helpers(client):
    doc, ids = helpers("Right")
    info = upload(client, doc)
    body = dict(rig=info["id"], video=seed_arm(client, n=12), start=0, end=11,
                side="Right", arm={"enabled": True})

    def get(endpoint, request):
        response = client.post("/api/" + endpoint, json=request)
        assert response.is_success, response.text
        return response

    disabled = {"enabled": True, "twist_bones": False}
    off = dict(body, arm=disabled)
    plain = get("axes", off).json()
    active = get("axes", body).json()
    assert active["frames"] == plain["frames"]
    assert get("axes", dict(off, wrist_offset=[0, 0, 0, 1])).json()["arm"] == plain["arm"]
    assert get("glb", off).content == get("glb", dict(off, wrist_offset=[0, 0, 0, 1])).content
    original = roundtrip_report.tracks(*rig.unpack(get("glb", off).content))
    added = roundtrip_report.tracks(*rig.unpack(get("glb", body).content))
    assert added.keys() - original.keys() == {(i, "rotation") for i in ids}
    for key, track in original.items():
        assert all(np.array_equal(a, b) for a, b in zip(track, added[key]))
    for node in ids[2:]:  # the synthetic elbow is a pure hinge
        rest = R.from_quat(doc["nodes"][node]["rotation"])
        assert (R.from_quat(added[node, "rotation"][1]) * rest.inv()).magnitude().max() > 1e-5
    body["wrist_offset"] = R.from_euler("y", 80, degrees=True).as_quat().tolist()
    arm = get("axes", body).json()["arm"]
    preview = get("arm_preview", dict(body, frame=0)).json()["arm"]
    assert arm["nodes"] == preview["nodes"]
    assert np.allclose(arm["frames"][0]["q"], preview["frames"][0]["q"])
    tracks = roundtrip_report.tracks(*rig.unpack(get("glb", body).content))
    off = dict(body, arm=disabled)
    legacy = roundtrip_report.tracks(*rig.unpack(get("glb", off).content))
    assert tracks.keys() - legacy.keys() == {(i, "rotation") for i in ids}
    for node in ids:
        k = next(i for i, row in enumerate(arm["nodes"]) if row["node"] == node)
        assert np.allclose(tracks[node, "rotation"][1][:-1], [f["q"][k] for f in arm["frames"]])


def test_helper_switch_does_not_change_a_rig_without_helpers(client):
    info = upload(client, body_rig())
    body = dict(rig=info["id"], video=seed_arm(client, n=8), start=0, end=7,
                side="Right", arm={"enabled": True},
                wrist_offset=R.from_euler("x", 90, degrees=True).as_quat().tolist())
    off = dict(body, arm={"enabled": True, "twist_bones": False})
    for endpoint in ("/api/axes", "/api/glb"):
        original = client.post(endpoint, json=off)
        assert original.is_success
        assert client.post(endpoint, json=body).content == original.content


def test_roll_brakes_before_tracked_wrist_reaches_pronation_limit():
    doc, _ = helpers("Right")
    r = rig.Rig(doc)
    fix = wristfix.WristFix(r, r.auto("Right"), R.identity())
    frames = []
    for i, twist in enumerate([fix.twist_centre]*3 + [fix.twist_window[1] - 1]):
        q = fix.rotation([twist, 0, 0]).as_quat().tolist()
        frames.append(dict(time=i/60, missing=False, rotations={"wrist": q}))
    limits = fix.roll_ranges(frames)
    for i, f in enumerate(frames):
        assert limits[f["time"]][1] == pytest.approx(
            wristfix.WRIST_TWIST_TARGET + 1 + (3-i)*wristfix.ROLL_SPEED/60
        )
    frames[2]["missing"] = True
    assert fix.roll_ranges(frames)[0][1] == wristfix.ROLL_LIMIT
