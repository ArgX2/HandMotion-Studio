"""Snap detection on made-up landmarks and the rebuild on the bundled standard rig."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.core import motion, rig
from src.refine import snap_detect, snap_refine

FPS = 60


def landmarks(thumb_middle, middle_palm):
    """Hand-centred points with the two distances (palm lengths) the detector looks at."""
    p = np.zeros((21, 3))
    p[9] = [0, 1, 0]
    p[13] = [0.2, 0.95, 0]
    centre = (p[0] + p[9] + p[13]) / 3
    p[12] = centre + [0, 0, middle_palm]
    p[4] = p[12] + [thumb_middle, 0, 0]
    return p * 0.09


def clip(rows, side="Left"):
    frames = [{"hands": [{"side": side, "score": 0.9, "world": landmarks(*r).tolist(), "image": np.zeros((21, 3)).tolist()}]} for r in rows]
    return frames, np.arange(len(rows)) / FPS


SNAP = [(1.2, 1.3)] * 20 + [(0.25, 0.6)] * 30 + [(0.4, 1.0), (0.6, 1.1)] + [(0.55, 0.3)] * 30


def test_snap_is_found():
    found = snap_detect.detect(*clip(SNAP), sides=("Left",))
    assert len(found) == 1 and found[0].auto
    assert found[0].land == 52 and found[0].contact == 20 and found[0].release == 50


@pytest.mark.parametrize(
    "rows",
    [
        [(1.0, 1.4)] * 30 + [(0.6, 0.3)] * 30,  # a fast fist: thumb and middle never met
        [(0.25, 0.6)] * 60 + [(1.0, 1.4)] * 30,  # a pinch that opens
        [(0.25, 0.9)] * 30 + [(0.6, 0.3)] + [(0.25, 0.9)] * 30,  # a one-frame tracking glitch
        [(0.25, 1.0 - 0.02 * min(i, 35)) for i in range(60)],  # the pinch closes slowly
    ],
)
def test_other_motion_is_not_a_snap(rows):
    assert not snap_detect.detect(*clip(rows), sides=("Left",))


def test_missing_hand_does_not_break_detection():
    frames, times = clip(SNAP)
    for i in (5, 30, 60):
        frames[i]["hands"] = []
    assert len(snap_detect.detect(frames, times, sides=("Left",))) == 1


@pytest.fixture(scope="module")
def rebuilt():
    glb = motion.standard_glb()
    doc, blob = rig.unpack(glb)
    r = rig.Rig(doc)
    mapping = r.auto("Left")
    mapping = mapping[0] if isinstance(mapping, tuple) else mapping
    hand = snap_refine.Hand(doc, blob, mapping, "Left")
    rest = {k: R.from_matrix(rig.orientation(r.local[mapping[k]])) for k in snap_refine.ROLES}

    def pose(middle):
        out = dict(rest)
        for k, v in zip((1, 2, 3), middle):
            out[f"middle{k}"] = hand.bend(f"middle{k}", rest[f"middle{k}"], v)
        return out

    held, closed = pose((50, 60, 40)), pose((85, 90, 55))
    frames = [{"time": i / FPS, "rotations": {k: v.as_quat().tolist() for k, v in (held if i < 52 else closed).items()}} for i in range(82)]
    source = motion.animate(doc, blob, mapping, {"frames": frames, "duration": 82 / FPS, "fps": FPS, "count": 82})
    tracked, times = clip(SNAP)
    snap = snap_detect.detect(tracked, times, sides=("Left",))[0]
    points = np.full((82, 21, 3), np.nan)  # no landmarks: the exported pose is used
    result, report = snap_refine.refine(source, mapping, "Left", snap, points, times, snap_refine.Options(perform=False))
    staged = snap_refine.refine(source, mapping, "Left", snap, points, times)
    return source, result, report, mapping, staged


def tracks(glb, mapping):
    doc, blob = rig.unpack(glb)
    a = doc["animations"][-1]
    return {r: snap_refine.accessor(doc, blob, a["samplers"][c["sampler"]]["output"]).copy() for c in a["channels"] for r in snap_refine.ROLES if c["target"]["node"] == mapping[r]}


def test_rebuild_touches_and_keeps_limits(rebuilt):
    _, _, report, _, _ = rebuilt
    after = report["after"]
    assert abs(after["contact_gap_mm"]["worst"]) < 3
    assert after["over_limit"] == 0
    assert after["hold_jitter_deg"] < 0.5
    assert after["snap_travel_deg"] > 40  # the release was not smoothed away
    assert report["samples"]["land"] - report["samples"]["release"] == 2


def test_rebuild_changes_only_its_window(rebuilt):
    source, result, report, mapping, _ = rebuilt
    old, new = tracks(source, mapping), tracks(result, mapping)
    first, last = report["samples"]["first"], report["samples"]["last"]
    for role in snap_refine.ROLES:
        same = np.abs((old[role] * new[role]).sum(1))
        assert np.allclose(np.linalg.norm(new[role], axis=1), 1, atol=1e-5)
        assert same[:first].min() > 1 - 1e-6 and same[last + 1 :].min(initial=1) > 1 - 1e-6


def test_staged_snap_keeps_the_rules_and_the_index_open(rebuilt):
    _, _, _, mapping, (glb, staged) = rebuilt
    hand = snap_refine.Hand(*rig.unpack(glb), mapping, "Left")
    end = R.from_quat(tracks(glb, mapping)["index1"][-1].astype(float))
    assert abs(hand.flexion("index1", end) - snap_refine.Options().index_open[0]) < 8
    assert staged["after"]["snap_travel_deg"] > 60
    assert staged["after"]["over_limit"] == 0
    # This rig has no skin: finger thickness is a guess, and the solve settles near 3 mm.
    assert abs(staged["after"]["contact_gap_mm"]["worst"]) < 4
