"""Hand tracking backends with automatic fallback.

``auto``      MediaPipe in VIDEO mode (it keeps following the hand between frames),
              then, for frames where it finds nothing, re-detection on a crop around
              the last known hand and around an RTMDet-hand box.
``mediapipe`` MediaPipe VIDEO mode only.
``legacy``    The previous behaviour: every frame detected independently (IMAGE mode).

Every hand gets ``source`` (which method found it) next to MediaPipe's ``score``.
The optional RTMDet-hand model only proposes a box; landmarks always come from
MediaPipe so the world coordinates keep one scale and one meaning.
"""

import os
from pathlib import Path

import numpy as np

BACKENDS = ("auto", "mediapipe", "legacy")
BOX_MEAN = np.array([103.53, 116.28, 123.675], np.float32)  # BGR
BOX_STD = np.array([57.375, 57.12, 58.395], np.float32)
CROP = 512
RECENT = 15  # frames a previous hand box stays useful


class BoxDetector:
    """RTMDet-nano hand detector (ONNX Runtime, CPU). Boxes only."""

    SIZE = 320

    def __init__(self, path, threshold=0.3):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(
            str(path), opts, providers=["CPUExecutionProvider"]
        )
        if self.session.get_outputs()[0].shape[-1] != 5:
            raise ValueError("Unsupported detector export")
        self.name = self.session.get_inputs()[0].name
        self.threshold = threshold

    def boxes(self, rgb):
        import cv2

        h, w = rgb.shape[:2]
        ratio = self.SIZE / max(h, w)
        small = cv2.resize(
            rgb[:, :, ::-1],
            (round(w * ratio), round(h * ratio)),
            interpolation=cv2.INTER_AREA,
        )
        canvas = np.full((self.SIZE, self.SIZE, 3), 114, np.uint8)
        canvas[: small.shape[0], : small.shape[1]] = small
        x = ((canvas.astype(np.float32) - BOX_MEAN) / BOX_STD).transpose(2, 0, 1)[None]
        dets = self.session.run(None, {self.name: x})[0][0]
        dets = dets[dets[:, 4] >= self.threshold]
        order = np.argsort(-dets[:, 4])
        return [(dets[i, :4] / ratio).tolist() for i in order]


def convert(result, source):
    def xyz(points):
        return [[p.x, p.y, p.z] for p in points]

    return [
        {
            "side": h[0].category_name,
            "score": h[0].score,
            "image": xyz(im),
            "world": xyz(w),
            "source": source,
        }
        for h, im, w in zip(
            result.handedness, result.hand_landmarks, result.hand_world_landmarks
        )
    ]


def bounds(hand, width, height):
    pts = np.array(hand["image"])[:, :2] * [width, height]
    return [*pts.min(0), *pts.max(0)]


class Tracker:
    def __init__(self, model, backend="auto", detector=None, video=True):
        if backend not in BACKENDS:
            raise ValueError(f"Unknown tracking backend: {backend}")
        # MediaPipe imports matplotlib even for headless inference; keep its cache writable.
        import mediapipe as mp

        self.mp = mp
        self.backend = backend
        self.video = video and backend != "legacy"
        self.fallback = backend == "auto"
        self.buffer = Path(model).read_bytes()
        self.engines = {}
        self.box = None
        if self.fallback and detector and Path(detector).exists():
            try:
                self.box = BoxDetector(detector)
            except Exception:  # noqa: BLE001 - the detector is optional
                self.box = None
        self.last = None  # (frame index, pixel box)
        self.stamp = -1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for engine in self.engines.values():
            engine.close()
        self.engines.clear()

    def engine(self, mode, confidence, hands):
        key = (mode, confidence, hands)
        if key not in self.engines:
            vision = self.mp.tasks.vision
            opts = vision.HandLandmarkerOptions(
                base_options=self.mp.tasks.BaseOptions(model_asset_buffer=self.buffer),
                running_mode=getattr(vision.RunningMode, mode),
                num_hands=hands,
                min_hand_detection_confidence=confidence,
                min_hand_presence_confidence=confidence,
                min_tracking_confidence=confidence,
            )
            self.engines[key] = vision.HandLandmarker.create_from_options(opts)
        return self.engines[key]

    def image(self, rgb):
        return self.mp.Image(
            image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)
        )

    def crop(self, rgb, box, pad):
        """Re-detect inside a padded square around box; landmarks map back to the full frame."""
        import cv2

        height, width = rgb.shape[:2]
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        side = max(box[2] - box[0], box[3] - box[1], 16) * pad
        x0, y0 = round(cx - side / 2), round(cy - side / 2)
        side = round(side)
        view = cv2.copyMakeBorder(
            rgb,
            max(0, -y0),
            max(0, y0 + side - height),
            max(0, -x0),
            max(0, x0 + side - width),
            cv2.BORDER_CONSTANT,
        )
        left, top = x0 + max(0, -x0), y0 + max(0, -y0)
        patch = cv2.resize(
            view[top : top + side, left : left + side],
            (CROP, CROP),
            interpolation=cv2.INTER_AREA,
        )
        return patch, x0, y0, side

    def retry(self, rgb, box, pad, source):
        height, width = rgb.shape[:2]
        patch, x0, y0, side = self.crop(rgb, box, pad)
        found = convert(self.engine("IMAGE", 0.3, 1).detect(self.image(patch)), source)
        for hand in found:
            hand["image"] = [
                [(x0 + x * side) / width, (y0 + y * side) / height, z * side / width]
                for x, y, z in hand["image"]
            ]
        return found

    def detect(self, index, millis, rgb):
        height, width = rgb.shape[:2]
        if self.video:
            self.stamp = max(self.stamp + 1, int(millis))
            hands = convert(
                self.engine("VIDEO", 0.5, 2).detect_for_video(
                    self.image(rgb), self.stamp
                ),
                "mediapipe-video",
            )
        else:
            hands = convert(
                self.engine("IMAGE", 0.5, 2).detect(self.image(rgb)), "mediapipe-image"
            )
        if not hands and self.fallback:
            if self.last and index - self.last[0] <= RECENT:
                hands = self.retry(rgb, self.last[1], 2.0, "mediapipe-crop-previous")
            if not hands and self.box:
                for box in self.box.boxes(rgb)[:2]:
                    hands = self.retry(rgb, box, 1.6, "mediapipe-crop-rtmdet")
                    if hands:
                        break
        if hands:
            self.last = (
                index,
                bounds(max(hands, key=lambda h: h["score"]), width, height),
            )
        return hands


def summary(frames, backend):
    sources = {}
    for f in frames:
        for h in f["hands"]:
            key = h.get("source", "unknown")
            sources[key] = sources.get(key, 0) + 1
    return {
        "backend": backend,
        "sources": sources,
        "frames_with_hands": sum(1 for f in frames if f["hands"]),
        "fallback_frames": sum(
            1
            for f in frames
            if f["hands"]
            and all(
                h.get("source", "").startswith("mediapipe-crop") for h in f["hands"]
            )
        ),
    }


def default_detector(root):
    return os.environ.get("HANDMOTION_DETECTOR") or Path(root) / "rtmdet_hand.onnx"
