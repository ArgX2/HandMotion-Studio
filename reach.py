"""How far the arm can follow a wrist position correction.

The arm IK stops at its reach (and at the joint limits of the shoulder swing), so a
`wrist_shift` beyond that moves nothing more while a stored value would keep growing: a dead
zone in front of the player's gizmo. `clamp` finds the largest shift, axis by axis, that the
arm still reaches within a few millimetres in every frame it reached without any shift, so the stored correction
never passes what is real.
"""

import copy

import numpy as np

import armrig

STEP = 10  # frames are tried at every STEP-th output sample while searching, all at the end
MIN_STEP = 0.001  # metres: precision of the stop
ROUNDS = 5
SLACK = 0.005  # metres the wrist may stop short of its target before the shift counts as out of reach


def shortfall(plan, m, rows, frames, options, smoothing, gap, tilt, shift):
    """Largest distance (metres) any frame's wrist stops short of its target with this shift."""
    shifted = None if shift is None or not np.any(shift) else np.asarray(shift, float)
    out = armrig.track(
        plan, m, rows, copy.deepcopy(frames), options, smoothing, gap, [], tilt, None, shifted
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
        self.base = None
        self.results = {}

    def run(self, sample, shift):
        plan, m, rows, options, smoothing, gap, tilt = self.args
        return shortfall(plan, m, rows, sample, options, smoothing, gap, tilt, shift)

    def ok(self, sample, shift):
        if self.base is None:  # what the arm misses with no shift at all (normally nothing)
            self.base = self.run(self.coarse, None)
        return self.run(sample, shift) <= self.base + SLACK

    def clamp(self, request):
        key = tuple(round(float(v), 4) for v in request)
        if key not in self.results:
            self.results[key] = self._clamp(np.asarray(request, float))
        return self.results[key]

    def _clamp(self, request):
        applied = np.zeros(3)
        for axis in range(3):
            want = request[axis]
            if abs(want) < MIN_STEP:
                continue
            trial = applied.copy()
            trial[axis] = want
            if self.ok(self.coarse, trial):
                applied = trial
                continue
            lo, hi = 0.0, 1.0
            for _ in range(ROUNDS):
                mid = (lo + hi) / 2
                trial[axis] = want * mid
                if self.ok(self.coarse, trial):
                    lo = mid
                else:
                    hi = mid
            applied[axis] = want * lo
        applied = np.round(applied, 3)
        # the search looked at a sample of the frames: confirm on all of them, backing off if needed
        for _ in range(8):
            if self.ok(self.frames, applied):
                break
            applied = np.round(applied * 0.97, 3)
        else:
            applied = np.zeros(3)
        return applied, bool(np.any(np.abs(applied - request) > MIN_STEP))


def clamp(plan, m, rows, frames, options, smoothing, gap, tilt, request):
    """(applied shift, True when it was cut) for a requested [x, y, z] in metres."""
    return Context(plan, m, rows, frames, options, smoothing, gap, tilt).clamp(request)
