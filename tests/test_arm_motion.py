"""Synthetic 60 Hz camera displacements and FK measurements of emitted IK tracks."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.arm import armrig
from src.core import rig
from tests.test_arm import evaluate
from tests.test_orientation import body_rig


def measure(path):
    r = rig.Rig(body_rig())
    m = r.auto("Right")
    plan = armrig.ArmPlan(r, m, "Right")
    t = np.arange(301) / 60
    x, y, z, turn = np.zeros((4, len(t)))

    def ramp(start):
        return (1 - np.cos(np.pi * np.clip(t - start, 0, 1))) / 2

    active = ramp(0.4) - ramp(2.7)
    if path == "reach":
        z[:] = -0.055 * active
        x[:] = 0.12 * (ramp(1.5) - ramp(2.7))
    elif path == "extend":
        z[:] = -(0.13 + 0.075 * np.sin(12 * t)) * active
        y[:] = 0.045 * active
    elif path == "rotate":
        turn[:] = 1.2 * np.sin(15 * t) * active
    elif path == "tremor":
        x[:] = 0.004 * np.sin(55 * t) * active
        z[:] = 0.003 * np.sin(64 * t) * active

    positions = np.column_stack((x, y, z))
    rows = [dict(time=s, position=p.tolist()) for s, p in zip(t, positions)]
    frames = [dict(time=s, missing=False, rotations={"wrist": q}, axes={})
              for s, q in zip(t, R.from_euler("z", turn[:, None]).as_quat())]
    options = armrig.ArmOptions(first_person=True, correct_from_wrist=path == "rotate")
    arm = armrig.track(plan, m, rows, frames, options, 0, None, [])
    pairs = arm["frames"]
    a, e, w = [np.array([evaluate(r, plan, pair, node) for pair in pairs])
               for node in (plan.ids["upperarm"], plan.ids["forearm"], plan.wrist)]
    def norm(v):
        return np.linalg.norm(v, axis=1)

    axis = (w - a) / norm(w - a)[:, None]
    pole = e - a - axis * np.sum(axis * (e - a), axis=1)[:, None]
    pole /= norm(pole)[:, None]
    flips = np.count_nonzero(np.sum(pole[1:] * pole[:-1], axis=1) < 0)
    targets = np.array([plan.first_person_target(p)[0]
                        for p in positions * ((plan.l1 + plan.l2) / 0.55)])
    reachable = norm(targets - a) <= plan.reach_max
    error = np.sqrt(np.mean(norm(w - targets)[reachable] ** 2))

    def acceleration(role):
        q = R.from_quat([pair[0][plan.ids[role]] for pair in pairs])
        velocity = (q[1:] * q[:-1].inv()).as_rotvec() * 60
        return np.sqrt(np.mean(norm(np.diff(velocity, axis=0) * 60) ** 2))

    drift = max(abs(norm(e - a) - plan.l1).max(), abs(norm(w - e) - plan.l2).max())
    back = max(np.linalg.norm(v[-1] - v[0]) for v in (a, e, w))
    return (flips, error * 1000, acceleration("clavicle"), acceleration("forearm"),
            drift, back * 1000, acceleration("upperarm"))


@pytest.mark.parametrize("path,mm,shoulder,elbow,upper", [
    ("reach", 0.4, 0.10, 1, 0.65),
    ("extend", 1.6, 0.2, 10, 5),
    ("rotate", 1e-6, 1e-6, 1e-6, 10),
    ("tremor", 1.4, 1e-5, 0.01, 0.02),
])
def test_tracking_motion(path, mm, shoulder, elbow, upper):
    flips, error, clavicle, forearm, drift, back, upperarm = measure(path)
    assert flips == 0
    assert error < mm
    assert clavicle < shoulder
    assert forearm < elbow
    assert upperarm < upper
    assert drift < 1e-12
    assert back < 0.001
    if path in ("reach", "extend"):
        assert clavicle > 0.02  # still follows a long reach
    if path == "rotate":
        assert upperarm > 1  # optional palm guidance remains active


def test_shift_through_pole_singularity_keeps_bend_continuous():
    r = rig.Rig(body_rig())
    m = r.auto("Right")
    plan = armrig.ArmPlan(r, m, "Right")
    _, anchor, pole = plan.first_person_target(np.zeros(3))
    # The projected downward pole reverses as the wrist passes directly above.
    shift = plan.a - anchor - 0.99 * plan.reach_max * armrig.unit(pole)
    rows = [dict(time=i / 60, position=[0, 0, z])
            for i, z in enumerate(np.r_[np.zeros(10), np.linspace(-0.02, 0.02, 41)])]
    frames = [dict(time=row["time"], missing=False) for row in rows]
    options = armrig.ArmOptions(first_person=True, shoulder=0)
    arm = armrig.track(plan, m, rows, frames, options, 0, None, [], shift=shift)
    q = R.from_quat([pair[0][plan.ids["upperarm"]] for pair in arm["frames"]])
    assert (q[1:] * q[:-1].inv()).magnitude().max() < np.radians(6)
