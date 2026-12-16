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


def test_no_shift_is_a_noop(client):
    out = reach(client, clip(client))
    assert out["wrist_shift"] == [0, 0, 0] and out["limited"] is False


def test_invalid_shift_is_rejected(client):
    res = client.post("/api/reach", json=clip(client, wrist_shift=[2.0, 0, 0]))
    assert res.status_code == 422
