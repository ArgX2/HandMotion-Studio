"""Turn a processed clip into a file-ready one: resolve gaps, report what was done."""

import json

import numpy as np

from src.core.errors import AppError, issue


def runs(indices):
    out = []
    for i in indices:
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def resolve_gaps(result, rest, mode, warnings):
    """Fill frames without a pose so a file can always be written.

    mode "hold" repeats the previous pose (the next one at the very start); "rest"
    uses the rig's rest rotation. Returns a summary of what was done.
    """
    frames = result["frames"]
    missing = [i for i, f in enumerate(frames) if f["missing"]]
    summary = {
        "frames": len(frames),
        "missing": len(missing),
        "ranges": runs(missing),
        "mode": mode,
        "interpolated": result["interpolated"],
    }
    todo = [i for i, f in enumerate(frames) if f["rotations"] is None]
    if not todo:
        return summary
    keys = (
        list(next(f for f in frames if f["rotations"] is not None)["rotations"])
        if len(todo) < len(frames)
        else None
    )
    have = [i for i, f in enumerate(frames) if f["rotations"] is not None]
    for i in todo:
        if mode == "rest" or not have:
            q = rest
        else:
            near = max((j for j in have if j < i), default=None)
            near = near if near is not None else min(j for j in have if j > i)
            q = np.array([frames[near]["rotations"][k] for k in keys])
        frames[i]["rotations"] = dict(
            zip(result["settings"]["selected"], np.asarray(q).tolist())
        )
    summary["mode"] = "rest" if mode == "rest" or not have else mode
    warnings.append(
        f"포즈가 없는 {len(todo)}개 프레임을 "
        + (
            "정지 자세(rest)로"
            if summary["mode"] == "rest"
            else "직전 자세 유지(hold)로"
        )
        + " 채웠습니다 (프레임 구간 "
        + ", ".join(f"{a}..{b}" if a != b else str(a) for a, b in summary["ranges"])
        + ")"
    )
    return summary


def strict_error(result):
    missing = [i for i, f in enumerate(result["frames"]) if f["missing"]]
    spans = ", ".join(f"{a}..{b}" for a, b in runs(missing))
    return AppError(
        issue(
            "OUT_GAP_STRICT",
            f"엄격 모드: 손이 없는 구간({len(missing)}개 프레임, {spans}) 때문에 출력을 멈췄습니다.",
            "출력 설정",
            "엄격 모드를 끄면 직전 자세 유지(hold)로 자동 처리합니다. 또는 누락 처리 방식을 hold/rest로 고르세요.",
            "hold",
            ranges=runs(missing),
        )
    )


def header(report):
    """ASCII JSON for the X-HandMotion-Report response header."""
    return json.dumps(report, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
