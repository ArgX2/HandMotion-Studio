"""Run a tracking backend over a local video and print quality metrics.

    python tools/eval_tracking.py VIDEO --backend auto [--image-primary] [--save obs.json]

Nothing leaves the machine. ``--visible A-B`` limits the detection-rate
denominator to the frames where the hand is known to be in view (default: all).
"""

import argparse
import json
import sys
import time
from pathlib import Path

import av

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tracking_metrics as T

from src.capture import tracking


def observe(path, backend, image_primary=False, limit=None):
    out, times = [], []
    start = time.time()
    with (
        tracking.Tracker(
            ROOT / "hand.task",
            backend,
            tracking.default_detector(ROOT),
            video=not image_primary,
        ) as tracker,
        av.open(str(path), format="mov", options={"protocol_whitelist": "file"}) as src,
    ):
        for i, frame in enumerate(src.decode(video=0)):
            if limit is not None and i >= limit:
                break
            t = float(frame.pts * frame.time_base)
            out.append(tracker.detect(i, t * 1000, frame.to_ndarray(format="rgb24")))
            times.append(t)
    return out, time.time() - start


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--backend", default="auto")
    ap.add_argument("--image-primary", action="store_true")
    ap.add_argument("--save")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    obs, seconds = observe(a.video, a.backend, a.image_primary, a.limit)
    if a.save:
        Path(a.save).write_text(json.dumps(obs))
    m = T.metrics(T.chosen(obs))
    T.show(f"{a.backend}{'+image' if a.image_primary else ''}", m)
    print(f"seconds {seconds:.1f} ({seconds / len(obs) * 1000:.0f} ms/frame)")
    frames = [{"hands": h} for h in obs]
    print(tracking.summary(frames, a.backend))
    print("long gaps", m["long_gaps"])
