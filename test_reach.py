"""The stored wrist position correction stops where the arm stops (no dead zone)."""

import numpy as np
import pytest

import rig
from test_orientation import (  # noqa: F401  (client is a fixture)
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
    import reach as module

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
    import reach as reach_module
    import server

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
    import server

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
