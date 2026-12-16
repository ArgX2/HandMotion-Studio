"""Manual wrist correction: added on top of the tracked rotation, kept inside wrist limits.

Synthetic rigs and hands only (see test_orientation.py); nothing here is about real footage.
"""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.core import rig
from src.arm import wristfix as wf
from tests.test_orientation import (  # noqa: F401  (client is a fixture)
    OFF,
    N_AXIS,
    THIRD_PERSON,
    angle,
    body_rig,
    client,
    finger_axis,
    observe,
    render,
)

SIDES = ["Right", "Left"]


def fixture(side, under=True):
    r = rig.Rig(body_rig(under))
    m = r.auto(side)
    return r, m


def make(side, delta, under=True):
    r, m = fixture(side, under)
    return wf.build(r, m, R.from_rotvec(delta, degrees=True).as_quat() if np.ndim(delta) else delta), r, m


def about(fix, axis, degrees):
    """World rotation of `degrees` about one of the forearm frame axes (0 across, 1 forearm, 2 palm normal)."""
    world = fix.rest_parent.as_matrix() @ fix.wrist_rest.as_matrix() @ fix.axes[:, axis]
    return R.from_rotvec(world * np.radians(degrees))


def at_rest(fix):
    return fix.wrist_rest


def same_angle(value, expected):
    """Twist compared on the circle: 192.6° and -167.4° are the same turn."""
    return abs((value - expected + 180.0) % 360.0 - 180.0) < 1e-6


def with_delta(side, delta_fn, under=True):
    r, m = fixture(side, under)
    probe = wf.WristFix(r, m, R.identity())
    fix = wf.WristFix(r, m, delta_fn(probe))
    return fix


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("axis", [0, 1, 2])
def test_small_correction_is_added_in_world_axes(side, axis):
    fix = with_delta(side, lambda p: about(p, axis, 20))
    rot, held = fix.apply(fix.wrist_rest)
    assert not held
    # Under the rest parent the hand ends up turned by exactly the world delta.
    expect = fix.delta * fix.rest_parent * fix.wrist_rest
    assert (fix.rest_parent * rot * expect.inv()).magnitude() < 1e-9


@pytest.mark.parametrize("side", SIDES)
def test_correction_follows_the_animated_forearm(side):
    fix = with_delta(side, lambda p: about(p, 2, 15))
    parent = R.from_euler("xyz", [30, -20, 50], degrees=True) * fix.rest_parent
    base = fix.wrist_rest
    rot, _ = fix.apply(base, parent)
    assert (parent * rot * (fix.delta * parent * base).inv()).magnitude() < 1e-9


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("axis, name", [(1, "twist"), (0, "flexion"), (2, "deviation")])
def test_each_motion_stops_at_its_limit(side, axis, name):
    for sign in (1, -1):
        fix = with_delta(side, lambda p: about(p, axis, sign * 150))
        rot, held = fix.apply(fix.wrist_rest)
        assert held
        angles = dict(zip(wf.NAMES, fix.angles(rot)))
        lo, hi = fix.twist_window if name == "twist" else wf.LIMITS[name]
        assert angles[name] == pytest.approx(hi if sign > 0 else lo, abs=1e-6)
        for other in wf.NAMES:
            if other != name:
                assert abs(angles[other]) < 1e-6  # a pure twist stays a pure twist


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("past", [1, -1])
def test_tracked_motion_past_a_limit_gets_a_margin_but_is_never_pulled_back(side, past):
    r, m = fixture(side)
    probe = wf.WristFix(r, m, R.identity())
    edge = probe.twist_window[1 if past > 0 else 0]
    beyond = edge + past * 15  # tracked twist already 15° past the limit
    base = probe.rotation([beyond, 0.0, 0.0])
    # a small push deeper is inside the margin around the tracked angle: it applies
    small = wf.WristFix(r, m, about(probe, 1, past * 10))
    rot, held = small.apply(base)
    assert not held
    assert same_angle(small.angles(rot)[0], beyond + past * 10)
    # a big push stops at the margin
    big = wf.WristFix(r, m, about(probe, 1, past * 120))
    rot, held = big.apply(base)
    assert held
    assert same_angle(big.angles(rot)[0], beyond + past * wf.SLACK["twist"])
    # coming back toward the range is always free
    back = wf.WristFix(r, m, about(probe, 1, -past * 40))
    rot, held = back.apply(base)
    assert not held
    assert same_angle(back.angles(rot)[0], beyond - past * 40)


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("under", [True, False])
def test_twist_window_is_centred_on_the_thumb_up_hand(side, under):
    r, m = fixture(side, under)
    probe = wf.WristFix(r, m, R.identity())
    lo, hi = probe.twist_window
    assert hi - lo == pytest.approx(170.0)
    forearm = probe.rest_parent.as_matrix() @ probe.wrist_rest.as_matrix() @ probe.axes[:, 1]
    thumb = r.world[m["thumb1"]][:3, 3] - r.world[m["wrist"]][:3, 3]
    turned = R.from_rotvec(forearm * np.radians(probe.twist_centre)).apply(thumb)

    def flat(v):
        v = v - forearm * (v @ forearm)
        return v / np.linalg.norm(v)

    assert angle(flat(turned), flat(np.array([0.0, 1.0, 0.0]))) < 1e-6  # thumb now points up


def test_no_correction_means_nothing_to_build():
    r, m = fixture("Right")
    assert wf.build(r, m, None) is None
    assert wf.build(r, m, [0, 0, 0, 1]) is None
    assert wf.build(r, m, [0, 0, 0, 0]) is None
    assert wf.build(r, m, [np.nan, 0, 0, 1]) is None


def hands_for(side, look, count=3):
    return [observe(side, look.as_matrix())] * count


def palm_world_delta(a, b):
    """Rotation that takes palm frame a to palm frame b (each as (finger, normal))."""
    return angle(a[0], b[0]), angle(a[1], b[1])


@pytest.mark.parametrize("under", [True, False])
@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("arm", [OFF, {"enabled": True, "first_person": False}])
def test_api_adds_the_world_turn_to_the_tracked_palm(client, side, under, arm):
    look = R.identity()  # palm to the camera: far from every limit of the test rig
    hands = hands_for(side, look)
    plain = render(client, hands, side, under, view="third_person", arm=arm)
    f0, n0 = plain.palm(0, side)
    delta = R.from_euler("y", 12, degrees=True)  # small: inside every limit
    out = render(
        client, hands, side, under, view="third_person", arm=arm,
        wrist_offset=delta.as_quat().tolist(),
    )
    f1, n1 = out.palm(0, side)
    assert angle(f1, delta.apply(f0)) < 1.0
    assert angle(n1, delta.apply(n0)) < 1.0
    assert not any("가동 범위" in w for w in out.report["warnings"])
    # Every frame moves by the same world turn; the offset is constant over the clip.
    for i in range(3):
        a, b = plain.palm(i, side), out.palm(i, side)
        assert angle(b[1], delta.apply(a[1])) < 1.0


@pytest.mark.parametrize("side", SIDES)
def test_api_without_offset_or_with_identity_is_unchanged(client, side):
    hands = hands_for(side, R.from_euler("x", 100, degrees=True))
    base = render(client, hands, side, view="third_person", arm=OFF)
    same = render(client, hands, side, view="third_person", arm=OFF, wrist_offset=[0, 0, 0, 1])
    for name in base.pos[0]:
        assert np.allclose(base.pos[0][name], same.pos[0][name], atol=1e-9), name


@pytest.mark.parametrize("arm", [OFF, {"enabled": True, "first_person": False}])
def test_api_reports_when_a_limit_held_the_correction_back(client, arm):
    hands = hands_for("Right", R.identity())
    out = render(
        client, hands, "Right", view="third_person", arm=arm,
        wrist_offset=R.from_euler("y", 170, degrees=True).as_quat().tolist(),
    )
    assert any("가동 범위" in w for w in out.report["warnings"])


def test_api_rejects_a_malformed_offset(client):
    hands = hands_for("Right", R.identity())
    for bad in ([0, 0, 1], [0, 0, 0, 1, 1], ["a", 0, 0, 1]):
        with pytest.raises(AssertionError):
            render(client, hands, "Right", view="third_person", arm=OFF, wrist_offset=bad)
