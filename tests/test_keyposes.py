"""Key-pose extraction on made-up motion, and editing on the bundled standard rig."""

import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.core import motion, rig
from src.refine import accents, flow, keyposes, snap_refine, springs, tension
from src.refine.keymotion import KeyMotion

FPS = 60


def path(stops, noise=0.0):
    """Curl 0..5 of 15 joints through (seconds, value) stops with soft timing, as quaternions."""
    t = np.arange(int(stops[-1][0] * FPS) + 1) / FPS
    at, value = np.array(stops, float).T
    k = np.clip(np.searchsorted(at, t, side="right") - 1, 0, len(at) - 2)
    w = (t - at[k]) / (at[k + 1] - at[k])
    curl = value[k] + (value[k + 1] - value[k]) * w * w * (3 - 2 * w)
    rng = np.random.default_rng(0)
    return [R.from_rotvec(np.outer(np.radians(curl * 16 + rng.normal(0, noise, len(t))), [1, 0, 0])).as_quat() for _ in range(15)]


def solved(stops, noise=0.0):
    values = path(stops, noise)
    track = keyposes.Track("fingers", [(i, "rotation") for i in range(15)], values, keyposes.Options.tolerance)
    return keyposes.solve(track, FPS, keyposes.Options())


def test_zero_five_three_keeps_only_the_turns():
    track = solved([(0, 0), (0.8, 5), (1.4, 3)])
    assert len(track.keys) == 3
    assert abs(track.keys[1] - 48) <= 3


def test_noise_makes_no_keys():
    assert len(solved([(0, 0), (0.8, 5), (1.4, 3)], noise=1.5).keys) == 3


def test_a_rest_becomes_a_hold():
    track = solved([(0, 0), (0.5, 5), (1.2, 5), (1.7, 1)])
    assert len(track.keys) == 4 and track.curves[1] is None
    new = keyposes.play(track, len(track.values[0]))[0]
    assert np.allclose(new[track.keys[1]], new[track.keys[2]])


def test_curves_start_and_end_on_the_keys():
    assert np.allclose(keyposes.bezier((0.4, 0, 0.6, 1), [0, 0.5, 1]), [0, 0.5, 1], atol=1e-6)


@pytest.fixture(scope="module")
def counted():
    doc, blob = rig.unpack(motion.standard_glb())
    r = rig.Rig(doc)
    mapping = r.auto("Left")
    mapping = mapping[0] if isinstance(mapping, tuple) else mapping
    hand = snap_refine.Hand(doc, blob, mapping, "Left")
    rest = {k: R.from_matrix(rig.orientation(r.local[mapping[k]])) for k in snap_refine.ROLES}
    still = R.from_matrix(rig.orientation(r.local[mapping["wrist"]]))
    frames = []
    for i in range(91):
        w = np.clip(i / 45, 0, 1) if i <= 45 else 1 - 0.5 * (i - 45) / 45
        pose = {k: hand.bend(k, v, 80 * w) if k in hand.fix.floors and k[:5] != "thumb" else v for k, v in rest.items()}
        frames.append({"time": i / FPS, "rotations": {k: v.as_quat().tolist() for k, v in (pose | {"wrist": still}).items()}})
    glb = motion.animate(doc, blob, mapping, {"frames": frames, "duration": 91 / FPS, "fps": FPS, "count": 91})
    return KeyMotion(glb, mapping, "Left").extract()


def again(m):
    return KeyMotion(m.source, m.mapping, m.side).load(json.loads(json.dumps(m.to_json())))


def test_motion_is_a_few_keys_and_survives_json(counted):
    keys = counted.tracks["fingers"].keys
    assert len(keys) <= 5 and any(abs(k - 45) <= 3 for k in keys)
    assert again(counted).to_json() == counted.to_json()
    assert counted.check()["difference_from_tracking_deg"]["fingers"]["mean"] < 3


def test_bend_changes_one_finger_of_one_key(counted):
    m = again(counted)
    before = m.describe(1)["bend_deg"]
    m.edit([{"op": "bend", "key": 1, "finger": "index", "degrees": [10, 20, 5]}])
    after = m.describe(1)["bend_deg"]
    assert after["index"] == [10, 20, 5] and after["ring"] == before["ring"]
    assert m.glb() != counted.glb()


def test_held_keys_stay_one_pose(counted):
    m = again(counted)
    m.edit([{"op": "ease", "key": 0, "curve": "hold"}, {"op": "bend", "key": 1, "finger": "pinky", "percent": 100}])
    assert m.describe(0) == m.describe(1)


def test_a_wrong_change_changes_nothing(counted):
    m = again(counted)
    for bad in ({"op": "bend", "key": 99, "finger": "index", "percent": 0}, {"op": "delete", "key": 0}, {"op": "nope", "key": 1}, {"op": "ease", "key": 0, "curve": [2, 0, 1, 1]}, {"op": "bend", "key": 1}):
        with pytest.raises(ValueError):
            m.edit([{"op": "bend", "key": 1, "finger": "index", "percent": 0}, bad])
        assert m.to_json() == counted.to_json()


def flex(frames, stop):
    """One joint turning at constant speed to 60 degrees within `stop` frames, then resting."""
    angle = 60 * np.clip(np.arange(frames) / stop, 0, 1)
    return R.from_rotvec(np.outer(np.radians(angle), [1, 0, 0])).as_quat(), angle


def test_a_hard_stop_overshoots_and_settles():
    def over(stop):
        q, angle = flex(120, stop)
        out = springs.apply([q], ["index"], [1], FPS, 1.0)[0]
        got = np.degrees(R.from_quat(out).as_rotvec()[:, 0])
        assert np.abs(got - angle).max() < springs.FINGER_MOST + 0.1
        assert abs(got[-1] - 60) < 0.1
        return got.max() - 60

    assert over(6) > 2 and over(6) > 2 * over(45)


def test_elastic_zero_is_the_plain_curve(counted):
    m = again(counted)
    m.edit([{"op": "feel", "elastic": 0, "snap": 0, "flow": 0, "tension": 0}])
    assert m.elastic == 0 and again(m).elastic == 0
    plain, springy = m.play(), counted.play()
    assert any(not np.allclose(plain[c], springy[c], atol=1e-3) for c in plain)
    for c in plain:
        assert np.allclose(plain[c], m.play(elastic=0)[c])


def test_each_finger_keeps_its_filmed_timing():
    n = 41
    t = np.linspace(0, 1, n)
    early, late = np.clip(t * 2, 0, 1), np.clip(t * 2 - 1, 0, 1)
    values = [R.from_rotvec(np.outer(np.radians(70 * w), [1, 0, 0])).as_quat() for w in (early, late)]
    track = keyposes.Track("fingers", [(0, "rotation"), (1, "rotation")], values, 12, keys=[0, n - 1], parts=["index", "pinky"])
    curve = keyposes.filmed(track, 0, n - 1, 0.2)
    index, pinky = (keyposes.bezier(keyposes.curve_of(curve, f), [0.5])[0] for f in ("index", "pinky"))
    assert index > 0.7 and pinky < 0.3


def whip(degrees=60, frames=6, n=120, jump=False):
    """A bent wrist: rest, one fast turn, rest; optionally a one-frame tracking jump later on."""
    t = np.clip((np.arange(n) - 50) / frames, 0, 1)
    angle = degrees * t * t * (3 - 2 * t)
    if jump:
        angle[90] += 40
    return R.from_rotvec(np.outer(np.radians(angle), [0, 0, 1])).as_quat()


def test_a_snap_is_found_and_a_tracking_jump_is_not():
    found = accents.find(whip(jump=True), FPS)
    assert len(found) == 1
    assert abs(found[0].start - 50) <= 1 and abs(found[0].end - 56) <= 1 and found[0].degrees > 55
    assert accents.find(whip(frames=40), FPS) == []


def test_there_and_back_is_two_snaps():
    q = np.vstack([whip()[:58], whip()[57:40:-1], whip()[:20]])
    assert len(accents.find(q, FPS)) == 2


def test_a_snap_prepares_overshoots_and_rests():
    q = whip()
    ready = accents.prepare(q, accents.find(q, FPS), FPS, 1.0)
    out = np.degrees(R.from_quat(springs.wrist(ready, np.eye(3)[[2, 0, 1]], FPS, 1.0)).as_rotvec()[:, 2])
    assert -3 < out[44:52].min() < -1
    assert 60.5 < out.max() < 64.1
    assert np.abs(out[70:] - 60).max() < 0.5 and np.abs(out[:44]).max() < 0.2
    assert np.allclose(springs.wrist(q, np.eye(3), FPS, 0), q)


def test_snap_keys_survive_the_reduction():
    q = whip()
    snap = accents.find(q, FPS)[0]
    track = keyposes.Track("wrist", [(0, "rotation")], [q], 4.0, parts=["wrist"])
    keyposes.solve(track, FPS, keyposes.Options(), wanted={snap.start, snap.end})
    assert {snap.start, snap.end} <= set(track.keys)
    kept = accents.compare(q, keyposes.play(track, len(q))[0], [snap], FPS)[0]
    assert 0.85 <= kept["speed_kept"] <= 1.15 and abs(kept["late_frames"]) <= 1


def test_files_from_before_the_wrist_track_still_load(counted):
    data = json.loads(json.dumps(counted.to_json()))
    wrist = data["tracks"].pop("wrist", None)
    if wrist is None:
        pytest.skip("this rig has no wrist channel")
    del data["snap"]
    arm = data["tracks"].setdefault("arm", {"bones": [], "keys": [{**k, "pose": []} for k in wrist["keys"]]})
    if len(arm["keys"]) != len(wrist["keys"]):
        pytest.skip("different keys")
    arm["bones"] += wrist["bones"]
    for a, w in zip(arm["keys"], wrist["keys"]):
        a["pose"] += w["pose"]
    m = KeyMotion(counted.source, counted.mapping, counted.side).load(data)
    assert m.snap == 0 and m.tracks["wrist"].keys == counted.tracks["wrist"].keys


def test_track_brings_one_finger_back(counted):
    m = again(counted)
    m.edit([{"op": "bend", "key": 1, "finger": "index", "percent": 5}, {"op": "bend", "key": 1, "finger": "ring", "percent": 5}])
    m.edit([{"op": "track", "key": 1, "finger": "index"}])
    now, was = m.describe(1)["bend_deg"], counted.describe(1)["bend_deg"]
    assert np.abs(np.subtract(now["index"], was["index"])).max() <= 4 and now["ring"] != was["ring"]


def drifting():
    """A finger that closes, and keeps opening slowly by 6 degrees while the pose is held."""
    t = np.arange(121) / FPS
    angle = 60 * np.clip(t / 0.4, 0, 1) - 6 * np.clip((t - 0.5) / 1.4, 0, 1)
    shake = np.random.default_rng(1).normal(0, 0.8, len(t))
    q = R.from_rotvec(np.outer(np.radians(angle + shake), [1, 0, 0])).as_quat()
    pose = lambda k: [q[k].copy()]
    track = keyposes.Track("fingers", [(0, "rotation")], [q], 12, keys=[0, 26, 120], poses=[pose(0), pose(70), pose(70)], curves=[(0.3, 0.3, 0.7, 0.7), None], parts=["index"])
    return track, angle


def angles(q):
    return np.degrees(R.from_quat(q).as_rotvec()[:, 0])


def test_flow_brings_back_the_drift_but_not_the_shaking():
    track, angle = drifting()
    held = keyposes.play(track, 121)
    assert np.ptp(angles(held[0])[30:]) < 0.01
    out = angles(flow.add(held, flow.leftover(track, FPS), 1.0)[0])
    assert out[35] - out[112] > 3.5
    assert np.abs(np.diff(out[35:115])).max() < 0.25


def test_flow_keeps_an_edited_pose():
    track, _ = drifting()
    away = R.from_rotvec([np.radians(-40), 0, 0])
    for k in (1, 2):
        track.poses[k] = [(R.from_quat(track.poses[k][0]) * away).as_quat()]
    line = keyposes.play(track, 121)
    out = flow.add(line, flow.leftover(track, FPS), 1.0)
    assert np.abs(angles(out[0]) - angles(line[0])).max() < 8


def test_flow_is_a_setting_that_undoes(counted):
    m = again(counted)
    with pytest.raises(ValueError):
        m.edit([{"op": "feel", "flow": 0.5}, {"op": "feel", "flow": 3}])
    assert m.flow == counted.flow == 1
    old = json.loads(json.dumps(counted.to_json()))
    del old["flow"]
    assert KeyMotion(m.source, m.mapping, m.side).load(old).flow == 0


def test_fingertips_trail_except_in_a_strike():
    def opened(frames):
        angle = 60 * (1 - np.clip((np.arange(80) - 30) / frames, 0, 1))
        return R.from_rotvec(np.outer(np.radians(angle), [1, 0, 0])).as_quat()

    slow, fast = opened(14), opened(3)
    late = angles(flow.trail(slow, [0, 30, 44, 79], FPS, 1.0)) - angles(slow)
    assert 2 < late.max() <= flow.TRAIL_MOST and np.abs(late[50:]).max() < 0.01
    assert np.allclose(flow.trail(fast, [0, 30, 33, 79], FPS, 1.0), fast)


def moved(start, stop, frames, count=160, at=40):
    x = np.clip((np.arange(count) - at) / frames, 0, 1)
    return start + (stop - start) * x * x * (3 - 2 * x)


def test_tension_ties_the_fingers_and_fades_at_rest():
    still = {f"{f}{k}": np.full(160, 80.0) for f in ("index", "middle", "ring", "pinky") for k in (1, 2, 3)}
    bends = {**still, "middle2": moved(80, 0, 9)}
    pull, cock = tension.pull(bends, np.zeros(160), FPS, 1.0)
    assert pull["ring2"].min() < -3 and pull["index2"].min() < -1  # dragged along, the ring finger more
    assert pull["pinky2"].min() > -0.01  # not tied to the middle finger directly
    assert pull["middle2"][36:40].max() > 0.5  # braces the other way first
    assert cock.max() > 0.1  # opening lets the wrist down
    assert all(abs(x[-1]) < 0.05 for x in pull.values())


def test_tension_of_the_wrist_closes_the_fingers():
    bends = {f"{f}{k}": np.full(160, 40.0) for f in ("index", "middle", "ring", "pinky") for k in (1, 2, 3)}
    pull, _ = tension.pull(bends, moved(0, -40, 12), FPS, 1.0)
    assert 2 < pull["index1"].max() <= tension.WRIST_MOST and abs(pull["index1"][30]) < 0.01


def test_tension_leaves_strikes_alone_and_undoes(counted):
    gap = np.full(160, 30.0)
    gap[34:41] = 0
    share = tension.share([0, 40, 43, 90, 96, 159], gap, FPS)
    assert (share[34:44] == 0).all() and 0 < share[32] < 1 and share[28] == share[80] == share[93] == 1
    old = json.loads(json.dumps(counted.to_json()))
    del old["tension"]
    m = again(counted)
    assert m.tension == 1 and KeyMotion(m.source, m.mapping, m.side).load(old).tension == 0
    with pytest.raises(ValueError):
        m.edit([{"op": "feel", "tension": 0.5}, {"op": "feel", "tension": 3}])
    assert m.tension == 1


def test_a_strike_does_not_stutter():
    angle = np.full(60, 50.0)
    angle[30], angle[31:] = 60, 95
    q = R.from_rotvec(np.outer(np.radians(angle), [1, 0, 0])).as_quat()
    step = np.diff(angles(springs.apply([q], ["middle"], [2], FPS, 1.0)[0]))
    assert (step[30:33] > 3).all()  # keeps closing after the blow, no stop in between


def test_a_joint_is_caught_softly_at_its_end():
    q = R.from_rotvec(np.outer(np.radians(np.linspace(20, -20, 41)), [1, 0, 0])).as_quat()
    out = angles(springs.within(q, np.array([0, 1.0, 0]), np.array([0, 1.0, 0]), np.array([1.0, 0, 0]), 0, 90))
    assert np.allclose(out[:21], np.linspace(20, 0, 21)) and -springs.GIVE <= out.min() < -2.9
    assert np.abs(np.diff(out, 2)).max() < 0.35
