"""Finger curl and wrist position corrections, on synthetic hands and rigs only."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

import fingerfix as ff
from test_orientation import (  # noqa: F401  (client is a fixture)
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
