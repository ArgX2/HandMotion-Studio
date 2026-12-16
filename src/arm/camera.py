"""Camera-to-rig coordinate transform for absolute wrist orientation.

MediaPipe landmarks live in camera axes: x right in the picture, y up, z toward the
camera (after rig.frames flips MediaPipe's y/z). A rig has its own body axes. This
module builds the 3x3 matrix that carries camera axes into rig world space, from

* the rig itself (shoulder line, head and pelvis when present; glTF +Z forward otherwise),
* how the footage was shot (``first_person`` or ``third_person``),
* an optional camera ``roll`` and ``pitch`` the caller knows about.

Nothing is guessed from the footage: a hand alone cannot reveal camera roll or pitch,
so they stay 0 unless the caller sets them. A hand also cannot tell a mirrored picture
from a real one; ``mirror`` therefore only follows the hand label (see server.py).
"""

import math
from typing import Literal

import numpy as np
from scipy.spatial.transform import Rotation as R

Kind = Literal["first_person", "third_person"]

# glTF convention used when the rig has no usable arm chain: faces +Z, its right is -X.
DEFAULT_AXES = (
    np.array([-1.0, 0.0, 0.0]),
    np.array([0.0, 1.0, 0.0]),
    np.array([0.0, 0.0, 1.0]),
)


def body_axes(r, mapping, side):
    """(right, up, forward) of the rig body in world space, and where they came from."""
    from src.arm import armrig  # local import: armrig imports rig, not this module
    from src.core.errors import AppError

    try:
        plan = armrig.ArmPlan(r, mapping, side)
    except (AppError, ValueError):  # no arm chain, or a sheared/mirrored bone
        return DEFAULT_AXES, "gltf-default"
    return (plan.view_right, plan.view_up, plan.view_forward), "rig"


def camera_tilt(roll_deg=0.0, pitch_deg=0.0):
    """Rotation of the camera frame: pitch up (+) about camera x, then roll about camera z.

    Roll is positive when the right edge of the picture is raised (counter-clockwise
    seen through the lens).
    """
    pitch, roll = math.radians(pitch_deg), math.radians(roll_deg)
    return (R.from_euler("z", roll) * R.from_euler("x", pitch)).as_matrix()


def camera_to_rig(axes, kind, roll=0.0, pitch=0.0):
    """3x3 matrix: camera (x right, y up, z toward camera) -> rig world.

    first_person: the camera looks the way the character looks (eyes, or behind them).
    third_person: the camera faces the character, so the picture's right is the
    character's left and the camera sits in front of it.
    """
    right, up, forward = axes
    if kind == "first_person":
        base = np.column_stack((right, up, -forward))
    else:
        base = np.column_stack((-right, up, forward))
    return base @ camera_tilt(roll, pitch)
