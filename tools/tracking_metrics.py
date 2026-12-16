"""Tracking quality metrics for per-frame hand observations (local files only).

Input: a list with one entry per video frame, each a list of hands
``{"side", "score", "image": [21][3], "world": [21][3]}``. One hand is
followed with ``follow.pick``. Frames where the hand is visible default to
every frame; pass ``visible`` to restrict the denominator.
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.capture import follow

BONES = [(a, a + 1) for f in range(5) for a in range(1 + 4 * f, 4 + 4 * f)] + [
    (0, 1 + 4 * f) for f in range(5)
]
TIPS = [4, 8, 12, 16, 20]


def chosen(obs, side="Right"):
    frames = [{"frame": i, "hands": h} for i, h in enumerate(obs)]
    seen = follow.counts(frames)
    if not seen[side] and seen["Left"]:
        side = "Left"
    return follow.pick(frames, side)


def gaps(mask):
    out, s = [], None
    for i, ok in enumerate([*mask, True]):
        if not ok and s is None:
            s = i
        if ok and s is not None:
            out.append((s, i - 1))
            s = None
    return out


def metrics(hands, fps=59.94, visible=None, gap_ms=80):
    n = len(hands)
    vis = np.ones(n, bool) if visible is None else np.asarray(visible, bool)
    ok = np.array([h is not None for h in hands])
    det = int((ok & vis).sum())
    g = gaps(ok | ~vis)
    limit = int(gap_ms / 1000 * fps + 1e-6)
    long = [x for x in g if x[1] - x[0] + 1 > limit]
    idx = np.flatnonzero(ok)
    world = np.array([hands[i]["world"] for i in idx])  # (k,21,3)
    rel = world - world[:, :1]
    lens = np.linalg.norm(
        world[:, [b[0] for b in BONES]] - world[:, [b[1] for b in BONES]], axis=2
    )
    cv = lens.std(0) / lens.mean(0)
    # velocity / acceleration only across consecutive detected frames
    cons = np.flatnonzero(np.diff(idx) == 1)
    vel = np.linalg.norm(np.diff(rel, axis=0)[cons], axis=2) * fps  # m/s
    c2 = np.flatnonzero((np.diff(idx)[:-1] == 1) & (np.diff(idx)[1:] == 1))
    acc = np.linalg.norm(np.diff(rel, 2, axis=0)[c2], axis=2) * fps**2
    tip = vel[:, TIPS] / fps
    return {
        "frames": n,
        "detected": det,
        "detect_rate": det / int(vis.sum()),
        "gaps": len(g),
        "gaps_over_limit": len(long),
        "max_gap": max((b - a + 1 for a, b in g), default=0),
        "bone_cv_mean": float(cv.mean()),
        "bone_cv_max": float(cv.max()),
        "acc_rms": float(np.sqrt((acc**2).mean())),
        "acc_p99": float(np.percentile(acc, 99)),
        "tip_jump_max_m": float(tip.max()),
        "tip_jump_p99_m": float(np.percentile(tip, 99)),
        "long_gaps": long,
    }


def show(name, m):
    print(
        f"{name:28s} det {m['detected']}/{m['frames']} ({m['detect_rate']:.1%}) "
        f"gaps {m['gaps']} >80ms {m['gaps_over_limit']} max {m['max_gap']} | "
        f"boneCV {m['bone_cv_mean']:.3f}/{m['bone_cv_max']:.3f} "
        f"acc {m['acc_rms']:.0f}/{m['acc_p99']:.0f} "
        f"tipjump {m['tip_jump_p99_m'] * 1000:.1f}/{m['tip_jump_max_m'] * 1000:.1f}mm"
    )
