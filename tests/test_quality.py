"""Interpolation, outlier, filter and tracking-fallback behaviour on synthetic observations."""

import copy
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation as R

from src.core import motion
from src.api import server as s
from src.capture import tracking

JOINTS = ["index1", "index2", "index3", "middle1"]
REST = np.tile([0, 0, 0, 1.0], (len(JOINTS), 1))


def rows(n=240, noise=0.0, seed=1):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        angle = 40 * np.sin(i / 40)
        q = [
            R.from_euler("x", angle * (j + 1) / 3 + rng.normal(0, noise), degrees=True)
            .as_quat()
            .tolist()
            for j in range(len(JOINTS))
        ]
        out.append(
            {
                "frame": i,
                "time": i / 60,
                "duration": 1 / 60,
                "rotations": dict(zip(JOINTS, q)),
            }
        )
    return out


def clip(**kw):
    base = {
        "video": "a" * 64,
        "start": 0,
        "end": 1,
        "selected": JOINTS,
        "fps": 60,
        "smoothing": 0,
        "outliers": 0,
        "denoise": 0,
    }
    return s.Clip(**{**base, **kw})


def angle(a, b):
    return np.degrees(
        motion.angles(
            np.array([a[k] for k in JOINTS]), np.array([b[k] for k in JOINTS])
        )
    ).mean()


def test_defaults_are_a_no_op_without_noise():
    data = rows()
    result = motion.process(copy.deepcopy(data), clip(), REST, [])
    assert result["interpolated"] == result["rejected"] == 0
    assert angle(result["frames"][100]["rotations"], data[100]["rotations"]) < 1e-6


def test_one_euro_removes_jitter_without_lag():
    clean = rows()
    noisy = rows(noise=3)
    raw = motion.process(copy.deepcopy(noisy), clip(), REST, [])["frames"]
    smooth = motion.process(copy.deepcopy(noisy), clip(denoise=0.5), REST, [])["frames"]
    err = lambda fr: np.mean(
        [
            angle(f["rotations"], c["rotations"])
            for f, c in zip(fr[10:-10], clean[10:-10])
        ]
    )
    assert err(smooth) < 0.7 * err(raw)
    # a symmetric (forward and backward) filter must not shift the waveform in time
    series = lambda fr: np.array([f["rotations"]["index3"][0] for f in fr])
    lags = {
        k: np.mean((series(smooth)[20 + k : 200 + k] - series(clean)[20:200]) ** 2)
        for k in range(-4, 5)
    }
    assert min(lags, key=lags.get) == 0


def test_outlier_frame_is_replaced_and_reported():
    data = rows()
    truth = data[100]["rotations"]
    data[100]["rotations"] = {
        k: R.from_euler("x", 150, degrees=True).as_quat().tolist() for k in JOINTS
    }
    off = motion.process(copy.deepcopy(data), clip(), REST, [])["frames"][100]
    on = motion.process(copy.deepcopy(data), clip(outliers=0.5), REST, [])
    assert angle(off["rotations"], truth) > 30
    assert on["rejected"] == 1 and on["frames"][100]["rejected"]
    assert angle(on["frames"][100]["rotations"], truth) < 2


def test_sustained_change_is_not_an_outlier():
    data = rows()
    for r in data[100:140]:
        r["rotations"] = {
            k: R.from_euler("x", 120, degrees=True).as_quat().tolist() for k in JOINTS
        }
    result = motion.process(copy.deepcopy(data), clip(outliers=1), REST, [])
    assert result["rejected"] <= 2 * motion.RUN_LIMIT


def gap(data, a, b):
    out = copy.deepcopy(data)
    for r in out[a:b]:
        r["rotations"] = None
    return out


def test_gap_limit_is_opt_in_and_marks_uncertain_frames():
    data = gap(rows(), 100, 130)  # 30 frames = 500 ms
    default = motion.process(
        copy.deepcopy(data), clip(gap_limit_ms=80, edge_hold=False), REST, []
    )
    assert default["interpolated"] == 0 and default["frames"][110]["missing"]
    assert any("Missing frames 100..129" in w for w in default["warnings"])
    longer = motion.process(copy.deepcopy(data), clip(gap_limit_ms=600), REST, [])
    assert longer["interpolated"] == 30 and longer["uncertain"] == 30
    assert not any(f["missing"] for f in longer["frames"])
    truth = rows()[115]["rotations"]
    assert angle(longer["frames"][115]["rotations"], truth) < 8
    assert any("longer than 80 ms" in w for w in longer["warnings"])


def test_short_gap_is_bridged_without_uncertainty_and_never_across_missing_ends():
    result = motion.process(gap(rows(), 100, 104), clip(gap_limit_ms=80), REST, [])
    assert result["interpolated"] == 4 and result["uncertain"] == 0
    edge = motion.process(
        gap(rows(), 0, 20), clip(gap_limit_ms=2000, edge_hold=False), REST, []
    )
    assert edge["frames"][5][
        "missing"
    ]  # no detection before the gap: nothing to bridge from
    # With edge_hold the leading stretch keeps the first detected pose instead.
    held = motion.process(gap(rows(), 0, 20), clip(), REST, [])
    assert not any(f["missing"] for f in held["frames"]) and held["held"] == 20
    first = held["frames"][20]["rotations"]
    assert angle(held["frames"][5]["rotations"], first) < 1e-6
    tail = motion.process(gap(rows(), 220, 240), clip(), REST, [])
    assert tail["held"] == 20 and not any(f["missing"] for f in tail["frames"])


def test_rejected_frame_without_neighbours_to_bridge_keeps_its_observation():
    data = rows(40)
    for r in data[10:30]:
        r["rotations"] = None
    data[30]["rotations"] = {
        k: R.from_euler("x", 170, degrees=True).as_quat().tolist() for k in JOINTS
    }
    result = motion.process(data, clip(outliers=1), REST, [])
    assert result["frames"][30]["rotations"] is not None


class Fake:
    """Stand-in for a MediaPipe landmarker returning prepared results."""

    def __init__(self, script):
        self.script = script
        self.calls = 0

    def detect_for_video(self, image, stamp):
        return self.detect(image)

    def detect(self, image):
        self.calls += 1
        return self.script(self.calls)

    def close(self):
        pass


def result(x=0.5, y=0.5, size=0.1):
    point = lambda i: SimpleNamespace(
        x=x + (i % 5) * size / 5, y=y + (i // 5) * size / 5, z=0.0
    )
    pts = [point(i) for i in range(21)]
    return SimpleNamespace(
        handedness=[[SimpleNamespace(category_name="Right", score=0.9)]],
        hand_landmarks=[pts],
        hand_world_landmarks=[pts],
    )


EMPTY = SimpleNamespace(handedness=[], hand_landmarks=[], hand_world_landmarks=[])


def tracker(tmp_path, backend, video, crop=None, primary=None):
    model = tmp_path / "m.task"
    model.write_bytes(b"x")
    t = tracking.Tracker(model, backend, None)
    t.video = video and backend != "legacy"
    engines = {
        "VIDEO": Fake(primary or (lambda n: result())),
        "IMAGE": Fake(primary or (lambda n: result())),
    }
    t.engine = lambda mode, confidence, hands: (
        Fake(crop or (lambda n: EMPTY)) if confidence == 0.3 else engines[mode]
    )
    return t


def test_unknown_backend_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        tracking.Tracker(tmp_path / "x", "nope")


def test_fallback_crop_around_the_last_hand_recovers_a_lost_frame(tmp_path):
    frame = np.zeros((200, 400, 3), np.uint8)
    seen = iter([result(0.5, 0.5), EMPTY, EMPTY])
    t = tracker(
        tmp_path,
        "auto",
        True,
        crop=lambda n: result(0.4, 0.4, 0.2),
        primary=lambda n: next(seen),
    )
    first = t.detect(0, 0, frame)
    assert first[0]["source"] == "mediapipe-video"
    lost = t.detect(1, 16, frame)
    assert lost and lost[0]["source"] == "mediapipe-crop-previous"
    xs = [p[0] for p in lost[0]["image"]]
    assert 0 < min(xs) and max(xs) < 1  # mapped back into full-frame coordinates
    far = t.detect(40, 700, frame)  # the previous box is too old to trust
    assert far == []


def test_mediapipe_backend_never_falls_back(tmp_path):
    t = tracker(
        tmp_path, "mediapipe", True, primary=lambda n: EMPTY, crop=lambda n: result()
    )
    t.last = (0, [0, 0, 50, 50])
    assert t.detect(1, 16, np.zeros((100, 100, 3), np.uint8)) == []


def test_legacy_backend_uses_independent_image_detection(tmp_path):
    t = tracker(tmp_path, "legacy", True)
    assert t.video is False
    assert (
        t.detect(0, 0, np.zeros((100, 100, 3), np.uint8))[0]["source"]
        == "mediapipe-image"
    )


def test_video_timestamps_always_increase(tmp_path):
    stamps = []
    t = tracker(tmp_path, "mediapipe", True)
    t.engine = lambda mode, c, h: SimpleNamespace(
        detect_for_video=lambda img, stamp: (stamps.append(stamp), EMPTY)[1]
    )
    t.image = lambda rgb: rgb
    for i in range(3):
        t.detect(i, 5.0, np.zeros((10, 10, 3), np.uint8))  # duplicated clock values
    assert stamps == sorted(set(stamps)) and len(stamps) == 3


def test_summary_counts_sources():
    frames = [
        {"hands": [{"source": "mediapipe-video"}]},
        {"hands": [{"source": "mediapipe-crop-rtmdet"}]},
        {"hands": []},
    ]
    info = tracking.summary(frames, "auto")
    assert info["frames_with_hands"] == 2 and info["fallback_frames"] == 1
    assert info["sources"] == {"mediapipe-video": 1, "mediapipe-crop-rtmdet": 1}


def test_missing_detector_model_is_not_fatal(tmp_path):
    model = tmp_path / "m.task"
    model.write_bytes(b"x")
    assert tracking.Tracker(model, "auto", tmp_path / "absent.onnx").box is None
    broken = tmp_path / "bad.onnx"
    broken.write_bytes(b"not a model")
    assert tracking.Tracker(model, "auto", broken).box is None
