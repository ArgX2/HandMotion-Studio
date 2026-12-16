"""How far the arm can follow a wrist position correction.

The arm IK stops at its reach (and at the joint limits of the shoulder swing), so a
`wrist_shift` beyond that moves nothing more while a stored value would keep growing: a dead
zone in front of the player's gizmo. Search one scalar along the requested direction.
"""

import numpy as np

from src.arm import armrig

STEP = 10  # frames are tried at every STEP-th output sample while searching, all at the end
MIN_STEP = 0.001  # metres: precision of the stop
COARSE_ROUNDS = 6
SLACK = 0.005  # metres the wrist may stop short of its target before the shift counts as out of reach


def shortfall(plan, m, rows, frames, options, smoothing, gap, tilt, shift, cancel=None):
    """Largest distance (metres) any frame's wrist stops short of its target with this shift."""
    shifted = None if shift is None or not np.any(shift) else np.asarray(shift, float)
    out = armrig.track(
        plan, m, rows, frames, options, smoothing, gap, [], tilt, None, shifted, reach_only=True,
        state=armrig.TrackState(False, cancel=cancel),
    )
    return out["max_reach_error"]


class Context:
    """Everything the search needs about one clip and arm setup (not the shift), kept between requests.

    Setting up (hand poses, motion filtering, the arm plan) and the no-shift baseline cost about as
    much as the whole search, and a gizmo drag asks for a new shift every time, so the server keeps a
    few of these and only the search itself is repeated.
    """

    def __init__(self, plan, m, rows, frames, options, smoothing, gap, tilt):
        self.args = (plan, m, rows, options, smoothing, gap, tilt)
        self.frames = frames
        self.coarse = frames[::STEP] or frames
        self.baselines = {}
        self.results = {}
        self.previews = {}
        self.latest_preview = None
        self.roll_bounds = (None, None)  # latest shift and its braking envelope

    def run(self, sample, shift, cancel=None):
        plan, m, rows, options, smoothing, gap, tilt = self.args
        return shortfall(plan, m, rows, sample, options, smoothing, gap, tilt, shift, cancel)

    def ok(self, sample, shift, cancel=None):
        extra = () if cancel is None else (cancel,)
        full = sample is self.frames
        if full not in self.baselines:
            self.baselines[full] = self.run(sample, None, *extra)
        return self.run(sample, shift, *extra) <= self.baselines[full] + SLACK

    def clamp(self, request, cancel=None):
        # Exact keys only. Even a smaller component on one axis can remove
        # compensation on another. Never reuse a result from a different ray.
        key = tuple(request)
        if key not in self.results:
            if len(self.results) >= 64:
                self.results.pop(next(iter(self.results)))
            self.results[key] = self._clamp(np.asarray(request, float), cancel)
        return self.results[key]

    def _clamp(self, request, cancel=None):
        length = np.linalg.norm(request)
        if not length or self.ok(self.frames, request, cancel):
            return request, False
        lo, hi = 0.0, 1.0
        # A sample proposes a starting point only. Its baseline can be
        # smaller than the full baseline, so neither boundary is conclusive.
        if len(self.frames) > STEP:
            left, right = lo, hi
            for _ in range(COARSE_ROUNDS):
                mid = (left + right) / 2
                if self.ok(self.coarse, request * mid, cancel):
                    left = mid
                else:
                    right = mid
            for scale in (left, right):
                if scale in (0, 1):
                    continue
                if self.ok(self.frames, request * scale, cancel):
                    lo = scale
                else:
                    hi = scale
                    break
        while (hi - lo) * length > MIN_STEP:
            mid = (lo + hi) / 2
            if self.ok(self.frames, request * mid, cancel):
                lo = mid
            else:
                hi = mid
        return request * lo, True


def clamp(plan, m, rows, frames, options, smoothing, gap, tilt, request):
    """(applied shift, True when it was cut) for a requested [x, y, z] in metres."""
    return Context(plan, m, rows, frames, options, smoothing, gap, tilt).clamp(request)
