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


def pick_both(frames, swaps=()):
    """One hand per side per frame for footage with two hands: [{"Right": hand|None, "Left": ...}].

    A label alone is not trusted, because MediaPipe flips labels when hands cross or turn.
    Each side remembers its last wrist; a hand continues the side whose recent wrist is close,
    and labels only decide when there is no usable history (or a tie).
    """
    sides = ("Right", "Left")
    last = {s: None for s in sides}
    last_at = {s: None for s in sides}
    vel = {
        s: (0.0, 0.0) for s in sides
    }  # wrist movement per frame, to predict crossings
    out = []
    for i, f in enumerate(frames):
        hands = sorted(f["hands"], key=lambda h: -h["score"])[:2]
        flip = any(a <= f["frame"] <= b for a, b in swaps)
        row = {s: None for s in sides}

        def label(h, flip=flip):
            if not flip:
                return h["side"]
            return "Left" if h["side"] == "Right" else "Right"

        def fresh(s, i=i):
            return last[s] is not None and i - last_at[s] <= FRESH

        def cost(h, s, i=i):
            if not fresh(s):
                return None
            k = i - last_at[s]
            ref = [last[s][0] + vel[s][0] * k, last[s][1] + vel[s][1] * k]
            return dist(wrist(h), ref)

        if len(hands) == 1:
            h = hands[0]
            want = label(h)
            other = "Left" if want == "Right" else "Right"
            c_want, c_other = cost(h, want), cost(h, other)
            if (
                c_other is not None
                and c_other <= LINK
                and (c_want is None or c_want > LINK or c_other < c_want * 0.5)
            ):
                want = other
            row[want] = h
        elif len(hands) == 2:
            a, b = hands
            if label(a) != label(b):
                pairs = {label(a): a, label(b): b}
            else:
                pairs = {label(a): a, ("Left" if label(a) == "Right" else "Right"): b}
            swapped = {"Right": pairs["Left"], "Left": pairs["Right"]}

            def total(p):
                parts = [cost(p[s], s) for s in sides]
                return None if None in parts else sum(parts)

            keep, flipped = total(pairs), total(swapped)
            row = (
                swapped
                if keep is not None and flipped is not None and flipped < keep * 0.6
                else pairs
            )
            if label(a) == label(b) and keep is not None and flipped is not None:
                row = swapped if flipped < keep else pairs
        for s in sides:
            if row[s]:
                w = wrist(row[s])
                if w is not None:
                    if last[s] is not None and i - last_at[s] <= FRESH:
                        k = i - last_at[s]
                        vel[s] = ((w[0] - last[s][0]) / k, (w[1] - last[s][1]) / k)
                    else:
                        vel[s] = (0.0, 0.0)
                    last[s] = w
                last_at[s] = i
        out.append(row)
    return out
