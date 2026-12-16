"""The stored wrist position correction stops where the arm stops (no dead zone)."""

import numpy as np
import pytest

from src.arm import armrig

from src.core import rig
from tests.test_orientation import (  # noqa: F401  (client is a fixture)
    OFF,
    body_rig,
    client,
    observe,
    seed,
)

ARM = {"enabled": True, "first_person": False}


def clip(client, side="Right", **extra):
    doc = body_rig(True)
    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(doc))})
    hands = [observe(side, np.eye(3), curl=0.2)] * 8
    body = {
        "rig": info.json()["id"], "video": seed(client, hands), "start": 0, "end": 7,
        "side": side, "smoothing": 0, "outliers": 0, "denoise": 0, "edge_hold": True,
        "arm": ARM,
    }
    body.update(extra)
    return body


def reach(client, body):
    res = client.post("/api/reach", json=body)
    assert res.is_success, res.text
    return res.json()


def short(client, body):
    return client.post("/api/axes", json=body).json()["arm"]["limited"]


@pytest.mark.parametrize("side", ["Right", "Left"])
def test_small_shift_is_kept_exactly(client, side):
    out = reach(client, clip(client, side, wrist_shift=[0.02, -0.01, 0.01]))
    assert out["wrist_shift"] == [0.02, -0.01, 0.01]
    assert out["limited"] is False and out["arm"] is True


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1, -1])
def test_far_shift_is_cut_to_what_the_arm_reaches(client, axis, sign):
    asked = [0.0, 0.0, 0.0]
    asked[axis] = 1.0 * sign
    body = clip(client, wrist_shift=asked)
    out = reach(client, body)
    applied = out["wrist_shift"]
    assert out["limited"] is True
    assert abs(applied[axis]) < 0.95  # an arm cannot follow a metre
    assert np.sign(applied[axis]) in (0, sign)
    assert [a for i, a in enumerate(applied) if i != axis] == [0.0, 0.0]
    # the cut value is reachable (asking for it again changes nothing), a bit more is not
    again = reach(client, dict(body, wrist_shift=applied))
    assert again["wrist_shift"] == applied and again["limited"] is False
    more = list(applied)
    more[axis] = float(np.clip(applied[axis] * 1.5 + 0.05 * sign, -1, 1))
    assert short(client, dict(body, wrist_shift=more)) > 0


def test_without_arm_tracking_nothing_limits_the_shift(client):
    out = reach(client, clip(client, wrist_shift=[0.9, 0, 0], arm=OFF))
    assert out["wrist_shift"] == [0.9, 0, 0] and out["limited"] is False and out["arm"] is False


@pytest.mark.parametrize("direction", [[0.8, -0.4, 0.3], [-0.45, 0.6, -0.83], [0.1, 0.7, -0.9]])
def test_clamp_keeps_oblique_direction(client, direction):
    body = clip(client, wrist_shift=direction)
    result = reach(client, body)
    assert result["limited"] and result["requested"] == direction
    applied = np.array(result["wrist_shift"])
    scale = applied / direction
    assert 0 < scale[0] < 1
    assert np.allclose(scale, scale[0], rtol=0, atol=1e-12)
    again = reach(client, dict(body, wrist_shift=applied.tolist()))
    assert not again["limited"] and again["wrist_shift"] == applied.tolist()


def test_full_baseline_includes_unobserved_peak_and_cache_keeps_distinct_rays():
    from src.arm import reach as module

    ctx = module.Context(None, None, [], list(range(23)), None, 0, None, None)

    def error(sample, shift):
        x = 0 if shift is None else shift[0]
        return max(0.05 if 7 in sample else 0, x - 0.1)

    ctx.run = error
    first, limited = ctx.clamp([0.2, 0.1, 0])
    assert limited and 0.154 <= first[0] <= 0.155
    small, limited = ctx.clamp([0.1, 0.00001, 0])
    other, _ = ctx.clamp([0.1, -0.00001, 0])
    assert not limited and small[1] == -other[1] == 0.00001


def test_no_shift_is_a_noop(client):
    out = reach(client, clip(client))
    assert out["wrist_shift"] == [0, 0, 0] and out["limited"] is False


def test_invalid_shift_is_rejected(client):
    res = client.post("/api/reach", json=clip(client, wrist_shift=[2.0, 0, 0]))
    assert res.status_code == 422


def test_repeated_requests_reuse_the_clip_setup_and_agree(client, monkeypatch):
    from src.arm import reach as reach_module
    from src.api import server

    server.REACH_CACHE.clear()

    built = []
    original = reach_module.Context.__init__

    def counting(self, *a, **k):
        built.append(1)
        original(self, *a, **k)

    monkeypatch.setattr(reach_module.Context, "__init__", counting)
    body = clip(client, wrist_shift=[1.0, 0.0, 0.0])
    first = reach(client, body)
    again = reach(client, dict(body, wrist_shift=[0.9, 0.0, 0.0]))  # a different shift, same clip
    assert len(built) == 1  # the setup and the no-shift baseline are not repeated
    assert again["wrist_shift"][0] <= first["wrist_shift"][0] + 0.12
    assert reach(client, body) == first  # the same request is answered from the cache
    assert len(built) == 1
    reach(client, dict(body, smoothing=0.3))  # a different clip setup is a new context
    assert len(built) == 2


@pytest.fixture(autouse=True)
def fresh_reach_cache():
    from src.api import server

    server.REACH_CACHE.clear()
    yield
    server.REACH_CACHE.clear()


def test_arm_preview_matches_the_full_result_for_that_sample(client):
    """/api/arm_preview is the same solver for one sample, so the editor can show the real arm share during a drag."""
    from scipy.spatial.transform import Rotation as R

    q = R.from_euler("xyz", [34, -32, 65], degrees=True).as_quat().tolist()
    body = clip(client, wrist_offset=q, wrist_shift=[0.02, 0.0, 0.0])
    full = client.post("/api/axes", json=body).json()
    for i in (0, 3, 7):
        pre = client.post("/api/arm_preview", json=dict(body, frame=i)).json()
        assert pre["frame"] == i and pre["arm"] is not None
        local = lambda arm, j: {n["role"]: R.from_quat(arm["frames"][j]["q"][k]) for k, n in enumerate(arm["nodes"])}  # noqa: E731
        a, b = local(pre["arm"], 0), local(full["arm"], i)
        for role in a:
            assert (a[role] * b[role].inv()).magnitude() < np.radians(1.0), (i, role)
        w = R.from_quat(pre["wrist"]) * R.from_quat(full["frames"][i]["rotations"]["wrist"]).inv()
        assert w.magnitude() < np.radians(1.0)


def test_arm_preview_without_arm_tracking_is_empty(client):
    assert client.post("/api/arm_preview", json=dict(clip(client, arm=OFF), frame=0)).json() == {"arm": None}


@pytest.mark.parametrize("angle,shift", [(0, .02), (80, 0), (80, .02), (180, 0)])
def test_preview_replays_history_across_gaps_and_seeks(client, angle, shift):
    from scipy.spatial.transform import Rotation as R
    from tests.test_twist_bones import helpers, upload

    doc, _ = helpers("Left")
    hands = [
        None if (i < 5 and angle == 180) or 36 <= i < 52 else
        observe("Left", R.from_euler("z", (1 if i < 65 else -1) * 1.3).as_matrix(),
                wrist_px=(.5 + .13*np.sin(i/7), .5))
        for i in range(90)
    ]
    body = dict(rig=upload(client, doc)["id"], video=seed(client, hands),
                start=0, end=89, side="Left", arm=ARM, gap="hold",
                edge_hold=False, gap_limit_ms=80, outliers=0, denoise=0,
                wrist_shift=[shift, 0, 0],
                wrist_offset=R.from_euler("x" if angle == 180 else "y", angle,
                                          degrees=True).as_quat().tolist())
    full = client.post("/api/axes", json=body).json()
    n = len(full["frames"])
    missing = [i for i, f in enumerate(full["frames"]) if f["missing"]]
    assert missing
    for i in [*range(0, n, 10), n-2, n-1, missing[-1], missing[-1]+1, 3]:
        pre = client.post("/api/arm_preview", json=dict(body, frame=i)).json()
        assert pre["arm"]["nodes"] == full["arm"]["nodes"]
        assert pre["arm"]["frames"][0] == full["arm"]["frames"][i]
        assert pre["wrist"] == (full["frames"][i]["rotations"] or {}).get("wrist")


def test_position_priority_and_direction_error(client):
    from scipy.spatial.transform import Rotation as R

    body = clip(client, wrist_offset=R.from_euler("y", 80, degrees=True).as_quat().tolist(),
                wrist_shift=[.02, 0, 0])
    for travel in (None, 0, 15, 30, 45):
        arm = ARM if travel is None else dict(ARM, wrist_travel_mm=travel)
        c = client.post("/api/axes", json=dict(body, arm=arm)).json()["arm"]["correction"]
        assert c["displacement_mm"]["max"] <= (travel or 0) + 1e-6
        assert 0 <= c["direction_error_deg"]["mean"] <= c["direction_error_deg"]["max"] + 1e-8
    for invalid in (-1, 46):
        bad = dict(body, arm=dict(ARM, wrist_travel_mm=invalid))
        assert client.post("/api/axes", json=bad).status_code == 422


def test_superseded_preview_is_abandoned_and_does_not_poison_the_cache(client):
    """While the user drags only the newest value matters: an older value's history solve stops, and a retry is still exact."""
    from src.arm import armrig
    from src.api import server
    from scipy.spatial.transform import Rotation as R

    def q(a):
        return R.from_euler("y", a, degrees=True).as_quat().tolist()

    body = clip(client, wrist_offset=q(30))
    full = client.post("/api/axes", json=body).json()
    last = len(full["frames"]) - 1
    with server.REACH_LOCK:
        ctx = server.reach_context(server.PreviewClip(**dict(body, frame=last)))
    preview = server.ArmPreview(ctx, server.PreviewClip(**dict(body, frame=last)))
    with pytest.raises(armrig.Cancelled):
        preview.at(ctx, last, lambda: True)  # a newer request arrived at once
    # the HTTP path: the old key's request is dropped (409) when the latest key changed, a later retry is exact
    ctx.latest_preview = "other"
    key = (tuple(body["wrist_offset"]), ())
    ctx.previews[key] = server.ArmPreview(ctx, server.PreviewClip(**dict(body, frame=last)))
    ctx.latest_preview = key
    pre = client.post("/api/arm_preview", json=dict(body, frame=last))
    assert pre.status_code == 200
    assert pre.json()["arm"]["frames"][0] == full["arm"]["frames"][last]


def test_elbow_direction_swivels_the_elbow_and_keeps_the_wrist(client):
    """The player's elbow angle turns the bend about the shoulder-wrist line only."""
    from tests.test_orientation import body_rig

    r = rig.Rig(body_rig(False))
    for side in ("Right", "Left"):
        plan = armrig.ArmPlan(r, r.auto(side), side)
        outward = plan.view_right if side == "Right" else -plan.view_right
        length = plan.l1 + plan.l2
        target = plan.a + length * 0.8 * plan.view_forward
        elbows, tips = [], []
        for deg in (-30, 0, 30):
            pose = {}
            tips.append(plan.solve(target, pole=-plan.view_up, pose=pose, elbow_deg=deg)[2])
            elbows.append(pose["elbow"])
        assert all(np.allclose(t, tips[0]) for t in tips)
        out = [e @ outward for e in elbows]
        assert out[0] < out[1] < out[2]


def test_an_abandoned_request_stops_the_reach_search(client):
    from src.api import server

    body = clip(client, wrist_shift=[0.9, 0.0, 0.0])
    with pytest.raises(armrig.Cancelled):
        server.solve_reach(server.Clip(**body), lambda: True)
    assert not server.REACH_LOCK.locked()
    assert reach(client, body)["limited"]  # nothing half-done was cached


def test_elbow_ranges_ease_in_and_own_the_elbow():
    options = armrig.ArmOptions(enabled=True, elbow_deg=10)
    spans = [(1.0, 2.0, 40.0)]
    assert armrig.elbow_at(options, spans, 1.5) == (40.0, 1.0)
    assert armrig.elbow_at(options, spans, 0.5) == (10, 1.0)  # outside: the whole-clip angle
    half, _ = armrig.elbow_at(options, spans, 1.0 - armrig.ELBOW_BLEND / 2)
    assert half == pytest.approx(25)

    auto = armrig.ArmOptions(enabled=True)
    assert armrig.elbow_at(auto, spans, 0.0) == (0, 0.0)  # untouched: the solver's elbow
    angle, hold = armrig.elbow_at(auto, [(1.0, 2.0, 0.0)], 1.5)
    assert (angle, hold) == (0, 1.0)  # a manual 0 is not "automatic"


def test_elbow_range_changes_only_its_frames(client):
    body = clip(client)
    plain = client.post("/api/axes", json=body).json()

    def change(first, last):
        ranged = dict(body, arm=dict(body["arm"], elbow_ranges=[dict(start=first, end=last, deg=45)]))
        out = client.post("/api/axes", json=ranged).json()
        role = [n["role"] for n in out["arm"]["nodes"]].index("upperarm")
        return [np.abs(np.subtract(a["q"][role], b["q"][role])).sum()
                for a, b in zip(plain["arm"]["frames"], out["arm"]["frames"])]

    assert change(body["start"], body["end"])[0] > 0.05
    assert max(change(body["end"] + 100, body["end"] + 200)) < 1e-9  # far away: no effect


def test_an_abandoned_result_request_stops_solving(client):
    from src.api import server

    body = clip(client)
    token = armrig.ABANDONED.set(lambda: True)
    try:
        with pytest.raises(armrig.Cancelled):
            server.axes(server.Clip(**body))
    finally:
        armrig.ABANDONED.reset(token)
    assert client.post("/api/axes", json=body).status_code == 200
