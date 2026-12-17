"""What the MCP tools do, on the one project an agent has open."""

import copy
import io
import json
import time
from pathlib import Path

import av
from scipy.spatial.transform import Rotation as R

from src.agent import project, render, report
from src.agent.client import DATA, Api, ApiError

LOOK_LIMIT = 6
FORMATS = {"blend": ".blend", "ue5": ".fbx", "fbx": ".fbx", "glb": ".glb", "axes": ".json"}
HISTORY = 50


class Session:
    def __init__(self, api=None, send_video=False, data=DATA):
        self.api = api or Api()
        self.send_video = send_video
        self.data = Path(data)
        self.state = None
        self.meta = None
        self.history = []
        self.saved_as = set()  # project names this session wrote

    def need(self):
        if self.state is None:
            raise ApiError("No project is open: call open_video or open_project first")
        return self.state

    # -- opening -----------------------------------------------------------

    def open_video(self, path, start=None, end=None, side=None, rig_path=None):
        file = Path(path).expanduser()
        if not file.is_file():
            raise ApiError(f"No such file: {file}")
        self.api.ensure()
        meta = self.api.upload("/videos", file)
        rig_id = self.api.upload("/rigs", rig_path)["id"] if rig_path else None
        if rig_id is None:
            rig_id = "mannequin" if self.api.get("/capabilities")["mannequin_available"] else "standard"
        last = len(meta["times"]) - 1
        settings = project.settings(start=start or 0, end=last if end is None else end)
        state = project.load({"version": 1, "video": meta["id"], "rig": rig_id, "settings": settings})
        frames = self.track(state)
        settings = state["settings"]
        settings["side"] = side or self.api.get(f"/raw/{meta['id']}", start=settings["start"], end=settings["end"], backend=settings["backend"])["suggested_side"] or "Right"
        state["mapping"] = self.api.post("/map", {"rig": rig_id, "side": settings["side"]})["mapping"]
        self.state, self.meta, self.history = state, meta, []
        return f"Opened {file.name}: {len(meta['times'])} frames, {meta['width']}x{meta['height']}, {meta['fps']:.1f} fps. Tracked {frames} frames.\n" + self.report()

    def list_projects(self):
        self.api.ensure()
        names = self.api.get("/projects")
        recent = self.api.get("/recent")
        lines = [f"{r['id']}: {r.get('side')} hand, frames {r.get('start')}-{r.get('end')}, saved {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['saved']))}" for r in recent]
        return "Recently saved:\n" + "\n".join(lines or ["(none)"]) + "\nAll names: " + ", ".join(names)

    def open_project(self, name):
        self.api.ensure()
        state = project.load(self.api.get(f"/projects/{name}"))
        self.meta = self.api.get(f"/videos/{state['video']}")
        self.track(state)
        self.state, self.history = state, []
        return f"Opened project {name}.\n" + self.settings_text() + "\n" + self.report()

    def track(self, state):
        """Analyse the clip's source frames (cached ones are not analysed again)."""
        s = state["settings"]
        job = self.api.post("/track", {"video": state["video"], "start": s["start"], "end": s["end"], "backend": s["backend"]})
        while job["status"] == "running":
            time.sleep(0.2)
            job = self.api.get(f"/jobs/{job['id']}")
        if job["status"] != "complete":
            raise ApiError("Tracking failed: " + job.get("error", job["status"]))
        state["tracked"] = {"start": s["start"], "end": s["end"]}
        return job["total"]

    # -- looking -----------------------------------------------------------

    def settings_text(self):
        state = self.need()
        changed = {k: v for k, v in state["settings"].items() if k in project.DEFAULTS and (v != project.DEFAULTS[k] or k in ("start", "end", "side"))}
        changed.pop("selected", None)
        return "settings (defaults omitted): " + json.dumps(changed, ensure_ascii=False)

    def solve(self):
        return self.api.post("/axes", project.clip(self.need()))

    def report(self):
        return report.text(self.solve(), self.need(), self.meta["times"])

    def look(self, frames=None, count=4):
        """PNG bytes and captions: tracked hand | result from the video's camera | arm from the side."""
        state = self.need()
        s = state["settings"]
        if not frames:
            count = max(1, min(count, LOOK_LIMIT))
            frames = [round(s["start"] + (s["end"] - s["start"]) * (i + 0.5) / count) for i in range(count)]
        if len(frames) > LOOK_LIMIT:
            raise ApiError(f"At most {LOOK_LIMIT} frames at a time")
        if bad := [f for f in frames if not s["start"] <= f <= s["end"]]:
            raise ApiError(f"Frames outside the clip ({s['start']}-{s['end']}): {bad}")
        frames = sorted(set(frames))
        clip = project.clip(state)
        response = self.api.request("POST", "/glb", json=clip)
        solved = self.solve()
        hands = solved["hands"] if solved.get("both") else {s["side"]: solved}
        side = s["side"] if s["side"] in hands else next(iter(hands))
        mapping = hands[side]["mapping"]
        arm_rows = self.api.post("/map", {"rig": state["rig"], "side": side, "mapping": mapping})["arm"]
        raw = self.api.get(f"/raw/{state['video']}", start=s["start"], end=s["end"], backend=s["backend"])["frames"]
        pictures = self.pictures(frames) if self.send_video else {}
        mirrored = s["mirror"] == "on" or any("좌우 반전해 처리" in w for w in hands[side].get("warnings", []))
        kind = s["view"]
        rows = []
        for f in frames:
            seconds = self.meta["times"][f] - self.meta["times"][s["start"]]
            seen, whole = render.result_panels(response.content, mapping, arm_rows, side, kind, 0, 0, seconds)
            detected = raw[f - s["start"]]["hands"]
            if not solved.get("both"):
                detected = sorted(detected, key=lambda h: h["side"] != side)[:1]
            tracked = render.tracked_panel(detected, self.meta["width"], self.meta["height"], pictures.get(f), mirrored)
            rows.append((f"frame {f}  ({seconds:.2f} s)  {side}{'  mirrored' if mirrored else ''}", [tracked, seen, whole]))
        out = io.BytesIO()
        render.sheet(rows).save(out, "PNG")
        caption = (
            "Columns: (1) tracked landmarks" + (" over the video" if self.send_video else " only; video pixels are not sent")
            + ", (2) exported result seen from the video's camera (compare finger shape with column 1), "
            "(3) result from the character's right side (right = forward) showing the arm. "
            "Finger colours: thumb red, index yellow, middle green, ring blue, pinky purple."
        )
        return out.getvalue(), caption

    def pictures(self, frames):
        path = self.data / Path(self.meta["url"]).name
        out = {}
        with av.open(str(path), format="mov", options={"protocol_whitelist": "file"}) as video:
            for index, frame in enumerate(video.decode(video=0)):
                if index in frames:
                    out[index] = frame.to_image()
                if index >= max(frames):
                    break
        return out

    # -- changing ----------------------------------------------------------

    def adjust(self, changes):
        """Apply the given changes, solve once to check them, and keep the old state for undo."""
        before = self.need()
        state = copy.deepcopy(before)
        s = state["settings"]
        last = len(self.meta["times"]) - 1
        simple = {
            "start": "start", "end": "end", "side": "side", "both": "both", "fps": "fps", "smoothing": "smoothing",
            "outliers": "outliers", "denoise": "denoise", "view": "view", "mirror": "mirror", "swaps": "swaps",
            "finger_curl": "fingerCurl", "finger_curls": "fingerCurls", "linked_fingers": "linkedFingers",
            "finger_lock": "fingerLock", "finger_free": "fingerFree", "wrist_shift": "wristShift",
        }
        for name, key in simple.items():
            if changes.get(name) is not None:
                s[key] = changes[name]
        if not 0 <= s["start"] <= s["end"] <= last:
            raise ApiError(f"start/end must satisfy 0 <= start <= end <= {last}")
        if (turn := changes.get("wrist_rotate_deg")) is not None:
            if len(turn) != 3:
                raise ApiError("wrist_rotate_deg takes [x, y, z]")
            s["wristOffset"] = R.from_euler("xyz", turn, degrees=True).as_quat().tolist() if any(turn) else None
        if changes.get("arm_enabled") is not None:
            s["arm"]["enabled"] = changes["arm_enabled"]
        if changes.get("elbow_deg") is not None:
            s["arm"]["elbow"] = changes["elbow_deg"]
        if changes.get("elbow_ranges") is not None:
            s["arm"]["elbowRanges"] = changes["elbow_ranges"]
        if changes.get("clear_finger_ranges"):
            s["fingerRanges"] = []
        if changes.get("add_finger_ranges"):
            s["fingerRanges"] = s["fingerRanges"] + [{"curl": 0, "ref": None, **r} for r in changes["add_finger_ranges"]]
        if state == before:
            raise ApiError("Nothing to change")
        if s["side"] != before["settings"]["side"]:
            state["mapping"] = self.api.post("/map", {"rig": state["rig"], "side": s["side"]})["mapping"]
        if any(s[k] != before["settings"][k] for k in ("start", "end", "backend")):
            self.track(state)
        self.state = state
        try:
            text = self.report()
        except ApiError:
            self.state = before
            raise
        self.history = (self.history + [before])[-HISTORY:]
        return "Applied.\n" + self.settings_text() + "\n" + text

    def undo(self):
        self.need()
        if not self.history:
            raise ApiError("Nothing to undo")
        self.state = self.history.pop()
        return "Undone.\n" + self.settings_text()

    # -- writing -----------------------------------------------------------

    def save(self, name=None, overwrite=False):
        state = self.need()
        name = name or f"agent-{state['video'][:12]}"
        if not overwrite and name not in self.saved_as and name in self.api.get("/projects"):
            raise ApiError(f"Project {name} already exists. Pick another name, or pass overwrite=true if the user wants it replaced.")
        self.api.request("PUT", f"/projects/{name}", json=state)
        self.saved_as.add(name)
        return f"Saved project '{name}'. In the editor: open the same page, type this name in the project field and press 불러오기."

    def export(self, format, path=None, overwrite=False):
        state = self.need()
        if format not in FORMATS:
            raise ApiError(f"format must be one of {', '.join(FORMATS)}")
        s = state["settings"]
        hand = "LR" if s["both"] else s["side"][0]
        target = Path(path).expanduser() if path else self.data / "exports" / f"HandMotion_{hand}_{s['start']}-{s['end']}_{format}{FORMATS[format]}"
        if target.suffix.lower() != FORMATS[format]:
            raise ApiError(f"A {format} export must end in {FORMATS[format]}")
        if target.exists() and not overwrite and path:
            raise ApiError(f"{target} exists. Pass overwrite=true if the user wants it replaced.")
        clip = project.clip(state)
        clip["fbx_preset"] = "ue5" if format == "ue5" else "default"
        endpoint = {"ue5": "/fbx"}.get(format, f"/{format}")
        response = self.api.request("POST", endpoint, json=clip)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(response.content)
        note = render.report_header(response)
        warnings = response.json().get("warnings", []) if format == "axes" else note.get("warnings", [])
        return f"Wrote {target.resolve()} ({len(response.content)} bytes)." + "".join(f"\nwarning: {w}" for w in warnings)
