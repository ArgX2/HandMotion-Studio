"""Find finger snaps in tracked landmarks, confirmed by the sound and the picture.

A snap is a sequence no tracking glitch repeats: thumb tip and middle tip stay together, then the
middle tip drops into the palm within about 50 ms and stays there. Distances are measured in palm
lengths (wrist to middle knuckle) of the hand-centred landmarks, so hand size and camera do not matter.
The click usually comes with an audio/video offset, so it is searched around the landing and only
adds confidence; so does a burst of picture motion around the hand.
"""

from dataclasses import asdict, dataclass

import av
import cv2
import numpy as np
from scipy.signal import butter, sosfiltfilt

DROP_SECONDS = 0.055  # the middle tip reaches the palm within this
MIN_DROP = 0.35  # palm lengths
TOUCH = 0.45  # thumb tip to middle tip, palm lengths, while pressed together
LANDED = 0.5  # middle tip to palm centre after the snap
HOLD = 0.10  # seconds the contact must last before the release
APART = 0.4  # seconds between two snaps of one hand
CLICK = (-0.05, 0.20)  # seconds around the landing in which its sound may come
AUTO = 0.7  # confidence from which a snap is used without asking


@dataclass
class Snap:
    side: str
    contact: int  # source frames
    release: int  # last frame pressed together
    land: int  # first frame with the middle finger in the palm
    settle: int
    confidence: float
    pose: float
    audio: float | None
    audio_offset: float | None  # seconds the click comes after the picture
    motion: float | None

    @property
    def auto(self):
        return self.confidence >= AUTO

    def to_json(self):
        return {**asdict(self), "auto": self.auto}


def hand_track(frames, side):
    """(N,21,3) hand-centred landmarks of one hand; NaN where it was not seen."""
    out = np.full((len(frames), 21, 3), np.nan)
    for i, f in enumerate(frames):
        hands = [h for h in f["hands"] if h["side"] == side]
        if hands:
            out[i] = np.asarray(max(hands, key=lambda h: h["score"])["world"], float)
    return out


def measures(p):
    """(thumb tip to middle tip, middle tip to palm centre) per frame, in palm lengths."""
    palm = np.linalg.norm(p[:, 9] - p[:, 0], axis=1)
    centre = (p[:, 0] + p[:, 9] + p[:, 13]) / 3
    return np.linalg.norm(p[:, 4] - p[:, 12], axis=1) / palm, np.linalg.norm(p[:, 12] - centre, axis=1) / palm


def ramp(x, low, high):
    return float(np.clip((x - low) / (high - low), 0, 1))


def median(values):
    values = values[np.isfinite(values)]
    return float(np.median(values)) if len(values) else float("nan")


def pose_events(points, times):
    """[(contact, release, land, settle, score)] from the landmarks of one hand (list indices)."""
    touch, palm = measures(points)
    n = len(times)
    found = []
    for land in range(1, n):
        first = int(np.searchsorted(times, times[land] - DROP_SECONDS))
        before = palm[first:land]
        if not np.isfinite(palm[land]) or not np.isfinite(before).any():
            continue
        top = first + int(np.nanargmax(before))
        drop = palm[top] - palm[land]
        if drop < MIN_DROP or palm[land] > LANDED:
            continue
        # The last frames before the release are motion blur: judge the contact before them.
        pressed = touch[int(np.searchsorted(times, times[top] - 0.05 - HOLD)) : max(int(np.searchsorted(times, times[top] - 0.03)), 1)]
        after = slice(land, int(np.searchsorted(times, times[land] + 0.12)))
        together, rests, apart = median(pressed), median(palm[after]), median(touch[after])
        if not (together < TOUCH and rests < LANDED and apart > together + 0.1):
            continue
        score = (ramp(drop, 0.2, 0.7) + ramp(TOUCH - together, -0.05, 0.15) + ramp(LANDED - rests, -0.05, 0.15) + ramp(apart - together, 0.05, 0.25)) / 4
        found.append((land, top, score))
    # one event per snap: the best-scored landing, the earliest on a tie
    kept = []
    for land, top, score in sorted(found, key=lambda e: (-round(e[2], 3), e[0])):
        if all(abs(times[land] - times[k[0]]) > APART for k in kept):
            kept.append((land, top, score))
    out = []
    for land, top, score in sorted(kept):
        release = top
        while release > 0 and not touch[release] < TOUCH:
            release -= 1
        contact, misses = release, 0
        for i in range(release, -1, -1):  # single bad frames do not end the contact
            if touch[i] < TOUCH:
                contact, misses = i, 0
            else:
                misses += 1
                if misses > 3:
                    break
        settle = min(int(np.searchsorted(times, times[land] + 0.3)), n - 1)
        out.append((contact, release, land, settle, score))
    return out


def clicks(path):
    """(times, dB above the surrounding level) of the high band in 2 ms steps, or None without sound."""
    with av.open(str(path)) as video:
        if not video.streams.audio:
            return None
        stream = video.streams.audio[0]
        parts, start = [], None
        for frame in video.decode(stream):
            start = frame.time if start is None else start
            data = frame.to_ndarray().astype(float)
            channels = len(frame.layout.channels)
            parts.append(data.mean(0) if frame.format.is_planar else data.reshape(-1, channels).mean(1))
            rate = frame.sample_rate
    if not parts:
        return None
    wave = np.concatenate(parts)
    step = int(rate * 0.002)
    if len(wave) < step * 50:
        return None
    high = sosfiltfilt(butter(4, [1500, min(8000, rate * 0.45)], "band", fs=rate, output="sos"), wave)
    count = len(high) // step
    level = 10 * np.log10((high[: count * step].reshape(count, step) ** 2).mean(1) + 1e-12)
    around = np.array([np.median(level[max(0, i - 100) : i + 100]) for i in range(count)])
    return start + np.arange(count) * 0.002, level - around


def click_near(sound, time):
    """(score, offset) of the loudest click around a landing."""
    when, above = sound
    inside = (when >= time + CLICK[0]) & (when <= time + CLICK[1])
    if not inside.any():
        return 0.0, None
    best = np.flatnonzero(inside)[np.argmax(above[inside])]
    score = ramp(above[best], 8, 20)
    return score, float(when[best] - time) if score > 0 else None


def picture_motion(path, frames, times, side, land, release):
    """How far picture change around the hand at the snap stands out from the frames before it."""
    first = max(release - 12, 0)
    boxes = [h["image"] for f in frames[first : land + 2] for h in f["hands"] if h["side"] == side]
    if not boxes:
        return None
    xy = np.concatenate(boxes)[:, :2]
    low, high = np.clip(xy.min(0) - 0.03, 0, 1), np.clip(xy.max(0) + 0.03, 0, 1)
    images = {}
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        stream.codec_context.thread_type = "AUTO"
        video.seek(int(max(times[first] - 0.05, 0) / stream.time_base), stream=stream)
        for frame in video.decode(stream):
            i = int(np.argmin(np.abs(times - frame.time)))
            if first <= i <= land + 1:
                h, w = frame.height, frame.width
                grey = frame.to_ndarray(format="gray")[int(low[1] * h) : int(high[1] * h), int(low[0] * w) : int(high[0] * w)]
                images[i] = cv2.resize(grey, (160, 160), interpolation=cv2.INTER_AREA).astype(float)
            if frame.time > times[land] + 0.05:
                break
    change = {i: float(np.abs(images[i] - images[i - 1]).mean()) for i in images if i - 1 in images}
    calm = [v for i, v in change.items() if i <= release - 2]
    burst = [v for i, v in change.items() if release <= i <= land + 1]
    if not calm or not burst:
        return None
    return ramp(max(burst) / (np.median(calm) + 0.5), 1.2, 3.0)


def detect(frames, times, video=None, sides=("Left", "Right")):
    """Snaps in tracked frames (dicts with "hands"), in time order. Indices are positions in `frames`."""
    times = np.asarray(times, float)
    sound = clicks(video) if video else None
    out = []
    for side in sides:
        for contact, release, land, settle, pose in pose_events(hand_track(frames, side), times):
            audio = offset = motion = None
            if sound:
                audio, offset = click_near(sound, times[land])
            if video:
                motion = picture_motion(video, frames, times, side, land, release)
            parts = [(pose, 0.6)] + [(v, w) for v, w in ((audio, 0.25), (motion, 0.15)) if v is not None]
            confidence = sum(v * w for v, w in parts) / sum(w for _, w in parts)
            out.append(Snap(side, contact, release, land, settle, round(confidence, 3), round(pose, 3), audio, offset, motion))
    return sorted(out, key=lambda s: s.land)
