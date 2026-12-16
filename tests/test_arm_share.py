"""Measure manual rotation sharing on a synthetic arm using forward kinematics."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.arm import armrig
from src.core import rig
from src.arm import wristfix
from tests.test_arm import evaluate
from tests.test_orientation import body_rig


def sample(axis, degrees, count=1, under=True, first_person=False):
    r = rig.Rig(body_rig(under))
    side = "Left" if first_person else "Right"
    m = r.auto(side)
    plan = armrig.ArmPlan(r, m, side)
    fix = wristfix.WristFix(r, m, R.identity(), plan.e)
    neutral = fix.rotation([fix.twist_centre, 0, 0])
    direction = (np.array([0., 1., 0.]) if axis == "y" else
                 (fix.rest_parent * fix.wrist_rest).apply(fix.axes[:, axis]))
    fix.delta = R.from_rotvec(direction * degrees, degrees=True)
    rows = [dict(time=i / 60, position=[0.02 * np.sin(i / 6), 0, 0], absolute=True)
            for i in range(count)]
    options = armrig.ArmOptions(enabled=True, first_person=first_person)
    if first_person:
        at = armrig.stance(plan, True)["frames"][0][0]
        neutral = fix.rest_parent.inv() * plan.parent_world(at) * neutral

    def run(correction):
        frames = [dict(time=row["time"], missing=False, axes={},
                       rotations={"wrist": neutral.as_quat().tolist()}) for row in rows]
        warnings = []
        result = armrig.track(plan, m, rows, frames, options, 0, None, warnings,
                              wrist_fix=correction)
        return result["frames"], frames, warnings, armrig.to_json(result)

    before, frames, _, plain_arm = run(None)
    after, output, warnings, arm = run(fix)
    assert "correction" not in plain_arm
    summary = arm["correction"]
    assert summary["requested"] == pytest.approx(abs(degrees))
    assert summary["displacement_mm"]["max"] <= armrig.WRIST_TRAVEL * 1000 + 1e-7
    assert summary["kind"] == ("wrist_rotation_limited" if warnings else None)
    values = []
    applied = []
    for plain, changed, f, g in zip(before, after, frames, output):
        q, _ = plain
        q2, _ = changed
        parent = plan.parent_world(q)
        local = R.from_quat(f["rotations"]["wrist"])
        final = R.from_quat(g["rotations"]["wrist"])
        old, _ = fix.apply(local, parent)
        goal = fix.delta * parent * local
        achieved = plan.parent_world(q2) * final
        applied.append(np.degrees((achieved * (parent * local).inv()).magnitude()))

        def positions(pair):
            return [evaluate(r, plan, pair, n) for n in
                    (plan.ids["upperarm"], plan.ids["forearm"], plan.wrist)]

        a, e, w = positions(plain)
        b, h, v = positions(changed)
        assert np.linalg.norm(w - v) <= armrig.WRIST_TRAVEL + 1e-10
        assert abs(np.linalg.norm(h - b) - plan.l1) < 1e-12
        assert abs(np.linalg.norm(v - h) - plan.l2) < 1e-12
        u = armrig.unit(w - a)
        x = e - a - u * ((e - a) @ u)
        # A wrist turn must not push the elbow in towards the body.
        outward = plan.view_right if side == "Right" else -plan.view_right
        u2 = armrig.unit(v - b)
        bent = armrig.unit(h - b - u2 * ((h - b) @ u2))
        assert bent @ outward >= min(0, armrig.unit(x) @ outward) - 0.02
        axis2 = armrig.unit(v - b)
        transport = R.from_matrix(armrig.arc(u, axis2))
        x = transport.apply(x)
        y = h - b - axis2 * ((h - b) @ axis2)
        swivel = np.degrees(np.arctan2(np.cross(x, y) @ axis2, x @ y))

        def angle(rot):
            return np.degrees(rot.magnitude())

        def change(role):
            node = plan.ids[role]
            return angle(R.from_quat(q2[node]) * R.from_quat(q[node]).inv())

        # Remove swivel before measuring signed axial roll, so a sign jump
        # cannot hide behind an unchanged rotation magnitude.
        swing = R.from_rotvec(axis2 * swivel, degrees=True) * transport
        bend = R.from_matrix(armrig.arc(swing.apply(armrig.unit(w-e)), armrig.unit(v-h)))
        roll = (bend * swing).inv() * plan.parent_world(q2) * parent.inv()
        signed = roll.as_rotvec(degrees=True) @ armrig.unit(w - e)
        values.append([angle(goal.inv() * parent * old), angle(goal.inv() * achieved),
                       change("forearm"), change("upperarm"), change("clavicle"),
                       swivel, angle(old * local.inv()), angle(final * local.inv()), signed])
    values = np.array(values)
    for role, column in zip(("forearm", "upperarm", "clavicle", "swivel", "wrist"), (2, 3, 4, 5, 7)):
        assert summary["joints"][role]["mean"] == pytest.approx(abs(values[:, column]).mean(), abs=1e-7)
    assert summary["applied"] == pytest.approx(dict(min=min(applied), mean=np.mean(applied), max=max(applied)))
    return values, warnings


@pytest.mark.parametrize("under", [True, False])
@pytest.mark.parametrize("count", [1, 31])
@pytest.mark.parametrize("axis,degrees", [(1, 40), (1, 90), (1, 150), (0, 50), (2, 20), (2, 35)])
def test_rotation_sharing(axis, degrees, count, under):
    data, warnings = sample(axis, degrees, count, under)
    old, error, fore, upper, clav, swivel, wrist0, wrist, roll = data.T
    assert np.max(abs(swivel)) <= wristfix.SWIVEL_LIMIT + 1e-8
    assert np.all(abs(np.diff(swivel)) <= wristfix.SWIVEL_SPEED / 60 + 1e-8)
    assert np.all(abs(np.diff(roll)) <= wristfix.ROLL_SPEED / 60 + 1e-8)
    if degrees == 150:
        assert np.all((error > 40) & (error < old - 10))
        assert any("가동 범위" in message for message in warnings)
    else:
        assert not warnings
        assert error.max() < 1e-6
    if axis == 1:
        assert np.all(fore > 0.55 * wrist0)
        assert np.all(wrist < 0.5 * wrist0)
        if degrees >= 90:
            assert upper.min() > 8
            assert clav.min() > 0.5
    else:
        assert wrist.max() < 0.8 * degrees
        assert fore.min() > 0.3 * degrees
    if degrees in (90, 35):
        assert old.min() > 3


@pytest.mark.parametrize("under", [True, False])
@pytest.mark.parametrize("count", [1, 31])
def test_left_ready_pose_shares_world_y_turn(under, count):
    data, warnings = sample("y", 80, count=count, under=under, first_person=True)
    assert not warnings
    assert data[:, 1].max() < 1e-6
    assert data[:, 7].max() <= 45  # the elbow may not swivel inward to take more
    assert np.all((5 < data[:, 4]) & (data[:, 4] < 10))
    assert np.all(abs(np.diff(data[:, 2:], axis=0)) < 1)


def test_no_offset_keeps_unmodified_ik_channels_bit_for_bit():
    r = rig.Rig(body_rig(False))
    m = r.auto("Right")
    plan = armrig.ArmPlan(r, m, "Right")
    options = armrig.ArmOptions(enabled=True, first_person=True)
    rows = [dict(time=0, position=[0, 0, 0], absolute=True)]
    frames = [dict(time=0, missing=False, axes={}, rotations={"wrist": [0, 0, 0, 1]})]
    arm = armrig.track(plan, m, rows, frames, options, 0, None, [])
    target, anchor, pole = plan.first_person_target(np.zeros(3))
    shoulder = armrig.shoulder_motion(plan, np.zeros((1, 3)), np.zeros(1), True, None, 0)
    expected, translation, _, _ = plan.solve(
        target, anchor=anchor, pole=pole, shoulder_wish=shoulder[0],
    )
    q, tr = arm["frames"][0]
    for node in expected:
        assert q[node].tobytes() == expected[node].tobytes()
    assert tr.tobytes() == translation.tobytes()
    wrist = plan.hold_world_orientation(R.identity(), expected).as_quat()
    if wrist[3] < 0:
        wrist = -wrist
    assert wrist.tobytes() == np.array(frames[0]["rotations"]["wrist"]).tobytes()
