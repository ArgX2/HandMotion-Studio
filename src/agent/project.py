"""The editor's saved-project format, and the Clip it sends to the server.

Agents work on the same state the editor saves, so either side can open the other's work.
`clip` mirrors clipBody in frontend/src/App.tsx and `from_flat` mirrors projectSettings in
frontend/src/logic.ts: change them together.
"""

import copy

ROLES = ["wrist"] + [f"{f}{i}" for f in ("thumb", "index", "middle", "ring", "pinky") for i in (1, 2, 3)]

DEFAULTS = {
    "start": 0,
    "end": 0,
    "side": "Right",
    "fps": 60,
    "smoothing": 0.2,
    "gap": None,
    "reference": None,
    "selected": ROLES,
    "swaps": [],
    "anyHand": True,
    "both": False,
    "backend": "auto",
    "outliers": 0.5,
    "denoise": 0.4,
    "gapLimit": 2000,
    "composite": None,
    "arm": {"enabled": True, "strength": 1},
    "armForearm": None,
    "armSkip": [],
    "strict": False,
    "fbxPreset": "default",
    "view": "first_person",
    "mirror": "auto",
    # Always written, so the editor does not fill them from corrections remembered in the browser.
    "wristOffset": None,
    "wristShift": None,
    "fingerCurl": 0,
    "fingerCurls": {},
    "fingerRanges": [],
    "linkedFingers": [],
    "fingerLock": False,
    "fingerFree": [],
}


def settings(**values):
    return {**copy.deepcopy(DEFAULTS), **values}


def from_flat(state):
    """Settings of a project saved as a plain Clip (tools/convert.py)."""
    renamed = {
        "any_hand": "anyHand",
        "gap_limit_ms": "gapLimit",
        "fbx_preset": "fbxPreset",
        "wrist_offset": "wristOffset",
        "wrist_shift": "wristShift",
        "finger_curl": "fingerCurl",
        "finger_curls": "fingerCurls",
        "finger_ranges": "fingerRanges",
        "linked_fingers": "linkedFingers",
        "finger_lock": "fingerLock",
        "finger_free": "fingerFree",
    }
    out = {renamed.get(k, k): v for k, v in state.items() if renamed.get(k, k) in DEFAULTS and v is not None}
    arm = state.get("arm") or {}
    if state.get("view") in (None, "auto"):
        out["view"] = "first_person" if arm.get("first_person") else "third_person"
    if arm:
        out["arm"] = {"enabled": bool(arm.get("enabled")), "strength": arm.get("strength", 1)}
        if arm.get("correct_from_wrist"):
            out["arm"]["correctFromWrist"] = True
        if arm.get("forearm") is not None:
            out["armForearm"] = arm["forearm"]
        if arm.get("skip"):
            out["armSkip"] = arm["skip"]
    return out


def load(state):
    """A project from any saved form, with every setting present."""
    given = state.get("settings")
    flat = not isinstance(given, dict)
    out = copy.deepcopy(state)
    out["settings"] = settings(**(from_flat(state) if flat else given))
    out.setdefault("rig", "standard")
    out.setdefault("mode", out["rig"] if out["rig"] in ("standard", "mannequin") else "custom")
    out.setdefault("mapping", None)
    out.setdefault("locked", [])
    out.setdefault("excluded", [])
    return out


def clip(state):
    s = state["settings"]
    excluded = set(state.get("excluded") or [])
    arm = s["arm"]
    body = {
        "video": state["video"],
        "start": s["start"],
        "end": s["end"],
        "side": s["side"],
        "fps": s["fps"],
        "rig": state["rig"],
        "selected": [r for r in s["selected"] if r not in excluded],
        "smoothing": s["smoothing"],
        "gap": s["gap"],
        "backend": s["backend"],
        "outliers": s["outliers"],
        "denoise": s["denoise"],
        "gap_limit_ms": s["gapLimit"],
        "edge_hold": True,
        "view": s["view"],
        "arm": {
            "enabled": bool(arm["enabled"]) and not s["composite"],
            "first_person": s["view"] == "first_person",
            "strength": arm["strength"],
            "correct_from_wrist": bool(arm.get("correctFromWrist")),
        },
    }
    if state.get("mapping"):
        mapping = {k: v for k, v in state["mapping"].items() if k not in excluded}
        # In both-hands mode `mapping` is the right hand; the other one is left to the server.
        body["mapping_left" if s["both"] and s["side"] == "Left" else "mapping"] = mapping
    if arm.get("elbow"):
        body["arm"]["elbow_deg"] = arm["elbow"]
    if arm.get("elbowRanges"):
        body["arm"]["elbow_ranges"] = arm["elbowRanges"]
    if s["armForearm"] is not None:
        body["arm"]["forearm"] = s["armForearm"]
    if s["armSkip"]:
        body["arm"]["skip"] = s["armSkip"]
    for key, name in (
        ("both", "both"),
        ("swaps", "swaps"),
        ("anyHand", "any_hand"),
        ("strict", "strict"),
        ("wristOffset", "wrist_offset"),
        ("wristShift", "wrist_shift"),
        ("fingerCurl", "finger_curl"),
        ("fingerCurls", "finger_curls"),
        ("fingerRanges", "finger_ranges"),
        ("linkedFingers", "linked_fingers"),
    ):
        if s[key]:
            body[name] = s[key]
    if s["reference"] is not None:
        body["reference"] = s["reference"]
    if s["composite"] and not s["both"]:
        body["composite"] = s["composite"]
    if s["mirror"] != "auto":
        body["mirror"] = s["mirror"]
    if s["fingerLock"] and not s["composite"]:
        body["finger_lock"] = True
        if s["fingerFree"]:
            body["finger_free"] = s["fingerFree"]
    return body
