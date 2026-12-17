"""Turn a solved clip (/api/axes) into a short summary an agent can act on."""

import bisect

import numpy as np

JUMP_DEG = 15  # turn of one joint between two 60 fps samples that is worth a look
JUMPS = 10


def ranges(frames):
    out = []
    for f in sorted(set(frames)):
        if out and f <= out[-1][1] + 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def source_frame(times, start, seconds):
    """Source video frame shown `seconds` after the clip's first frame."""
    t = times[start] + seconds + 1e-6
    return max(0, bisect.bisect_right(times, t) - 1)


def jumps(frames, fps):
    """(degrees, sample index, part) of the sudden turns, strongest first, one per moment and part."""
    limit = JUMP_DEG * 60 / fps
    found = []
    for i in range(1, len(frames)):
        before, after = frames[i - 1].get("rotations"), frames[i].get("rotations")
        if not before or not after:
            continue
        worst = {}
        for role, q in after.items():
            if role in before:
                angle = float(np.degrees(2 * np.arccos(min(1.0, abs(np.dot(before[role], q))))))
                part = role.rstrip("123")
                worst[part] = max(worst.get(part, 0), angle)
        found += [(angle, i, part) for part, angle in worst.items() if angle > limit]
    out = []
    # equal turns (there and back): the earlier one, where the glitch starts
    for angle, i, part in sorted(found, key=lambda x: (-round(x[0], 1), x[1])):
        if all(p != part or abs(i - j) > fps // 4 for _, j, p in out):
            out.append((angle, i, part))
    return out[:JUMPS]


def hand_text(result, times, start):
    frames = result["frames"]
    source = [source_frame(times, start, f["time"]) for f in frames]
    lines = [f"  samples: {len(frames)} at {result['fps']} fps ({result['duration']:.2f} s)"]
    for key, label in (
        ("missing", "no pose"),
        ("uncertain", "low confidence (long gap bridged)"),
        ("interpolated", "interpolated"),
        ("rejected", "outlier replaced"),
        ("held", "held at clip edge"),
    ):
        hit = [source[i] for i, f in enumerate(frames) if f.get(key)]
        if hit:
            lines.append(f"  {label}: {len(set(hit))} source frames: {ranges(hit)}")
    found = jumps(frames, result["fps"])
    if found:
        lines.append("  sudden turns (part, source frame, degrees per sample): " + "; ".join(f"{p} @{source[i]} {a:.0f}" for a, i, p in found))
    arm = result.get("arm")
    if arm:
        lines.append(f"  arm: {arm['limited']} samples limited by reach or joint range (position is an estimate)")
    lines += [f"  warning: {w}" for w in result.get("warnings", [])]
    return "\n".join(lines)


def text(result, state, times):
    s = state["settings"]
    out = [f"source frames {s['start']}-{s['end']}, rig {state['rig']}"]
    if result.get("both"):
        for side, one in result["hands"].items():
            out += [f"{side} hand:", hand_text(one, times, s["start"])]
        out += [f"note: {n}" for n in result.get("notes", [])]
    else:
        out += [f"{s['side']} hand:", hand_text(result, times, s["start"])]
    return "\n".join(out)
