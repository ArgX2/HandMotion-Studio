"""Pick the tracked hand per frame, tolerating MediaPipe handedness flips."""

import math

# Largest wrist jump (normalized image units) between neighbouring frames that still counts as the same hand.
LINK = 0.2
# A reference wrist older than this many frames says little about where the hand is now,
# so the distance limit only applies to a reference this close; otherwise the nearest hand is used.
FRESH = 6


def wanted(side, frame, swaps):
    swapped = any(a <= frame <= b for a, b in swaps)
    return ("Left" if side == "Right" else "Right") if swapped else side


def wrist(hand):
    return hand["image"][0][:2] if hand.get("image") else None


def dist(a, b):
    return 0.0 if a is None or b is None else math.dist(a, b)


def best(hands):
    return max(hands, key=lambda h: h["score"], default=None)


def pick(frames, side, swaps=(), any_hand=True):
    """One hand (or None) per frame.

    A label match always wins, so two-hand footage keeps the plain side filter.
    Without a match, the hand continuous with the neighbouring tracked wrist is
    accepted as the same hand even when its label flipped.
    """
    chosen = [
        best([h for h in f["hands"] if h["side"] == wanted(side, f["frame"], swaps)])
        for f in frames
    ]
    if not any_hand:
        return chosen
    anchors = [i for i, h in enumerate(chosen) if h]
    last = None
    last_at = None
    for i, f in enumerate(frames):
        if chosen[i]:
            last = wrist(chosen[i]) or last
            last_at = i
            continue
        if not f["hands"] or any(a <= f["frame"] <= b for a, b in swaps):
            continue  # manual swaps are explicit: never override them
        ref, age = last, i - last_at if last_at is not None else None
        if ref is None:
            nxt = next((j for j in anchors if j > i), None)
            ref = wrist(chosen[nxt]) if nxt is not None else None
            age = nxt - i if nxt is not None else None
        if ref is None:
            hand = best(f["hands"])
        else:
            hand = min(f["hands"], key=lambda h: dist(wrist(h), ref))
            if age <= FRESH and dist(wrist(hand), ref) > LINK:
                continue
        chosen[i] = hand
        last = wrist(hand) or last
        last_at = i
    return chosen


def counts(frames):
    out = {"Left": 0, "Right": 0}
    for f in frames:
        for h in f["hands"]:
            out[h["side"]] = out.get(h["side"], 0) + 1
    return out
