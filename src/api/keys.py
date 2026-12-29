"""Key-pose routes of the editor: extract, change, export. Everything stays on this PC."""

import re
from typing import Annotated, Literal

from fastapi import HTTPException, Path as InPath
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from src.agent.client import ApiError
from src.refine import keypack
from src.refine.keymotion import KeyMotion
from src.refine.keyposes import Options

Name = Annotated[str, InPath(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
FILES = {"motion.blend", "motion_ue5.fbx", "motion.glb", "keyposes.png", "keyposes_video.png", "AI_GUIDE.md", "keyposes.json"}


class Changes(BaseModel):
    changes: list[dict] = Field(default_factory=list, max_length=500)
    restore: dict | None = None  # an earlier `state`, for undo


def preview(name, motion):
    """What the editor shows: the keys, the check and every sample for the 3D view."""
    played = motion.play()
    count = motion.count - 1  # the last sample only closes the file
    roles = [(motion.role.get(node, "wrist"), values.round(5).tolist()) for (node, path), values in played.items() if path == "rotation" and (node in motion.role or node == motion.mapping["wrist"])]
    nodes = {str(node): values.round(5).tolist() for (node, path), values in played.items() if path == "rotation" and node not in motion.role}
    moves = {str(node): values.round(5).tolist() for (node, path), values in played.items() if path == "translation"}
    state = motion.to_json()
    checked = motion.check()
    keys = {n: [{k: v for k, v in key.items() if k != "pose"} for key in t["keys"]] for n, t in state["tracks"].items()}
    return {
        "name": name, "side": motion.side, "fps": state["fps"], "count": count, "elastic": motion.elastic, "snap": motion.snap, "flow": motion.flow, "tension": motion.tension, "keys": keys, "state": state,
        "problems": checked["problems"], "snaps": checked["wrist_snaps"], "frames": [{role: v[i] for role, v in roles} for i in range(count)],
        "nodes": nodes, "translations": moves,
    }


def named(clip):
    return re.sub(r"[^A-Za-z0-9_-]", "", f"editor-{clip.video[:12]}-{clip.side}")


def register(app, server):
    """server is the src.api.server module."""

    def failed(work):
        try:
            return work()
        except ApiError as e:
            raise HTTPException(404 if "No key poses" in str(e) else 422, str(e)) from None
        except RuntimeError as e:
            raise HTTPException(500, {"code": "KEYPOSES_EXPORT_FAILED", "message": "핵심 자세 파일을 만들지 못했습니다.", "fix": str(e)[-400:]}) from None

    @app.post("/api/keyposes")
    def extract(clip: server.Clip, tolerance: Annotated[float, Field(ge=3, le=40)] = Options.tolerance):
        if clip.both or clip.composite:
            raise HTTPException(422, "핵심 자세는 한 손만 선택하고 기존 동작 합성을 끈 상태에서 추출할 수 있습니다.")

        def work():
            glb, _ = server.build_glb(clip)
            mapping = server.axes(clip)["mapping"]
            meta = clip.meta()
            name = named(clip)
            view = "first_person" if clip.view == "auto" and clip.arm.first_person else "third_person" if clip.view == "auto" else clip.view
            options = Options.detail(tolerance)
            motion, source = keypack.start(name, glb, mapping, clip.side, meta, clip.start, clip.end, view, options)
            keypack.store(name, motion, {**source, "clip": clip.model_dump(mode="json")})
            return preview(name, motion)

        return failed(work)

    @app.post("/api/keyposes/find")
    def find(clip: server.Clip):
        """Key poses made earlier from exactly these settings, or null."""
        name = named(clip)
        try:
            motion, source = keypack.read(name)
        except (ApiError, OSError, ValueError, KeyError):
            return None
        return preview(name, motion) if source.get("clip") == clip.model_dump(mode="json") else None

    @app.post("/api/keyposes/{name}/edit")
    def change(name: Name, body: Changes):
        def work():
            motion, source = keypack.read(name)
            if body.restore is not None:
                try:
                    motion = KeyMotion(motion.source, motion.mapping, motion.side).load(body.restore)
                    motion.play()
                except (KeyError, TypeError, IndexError):
                    raise ApiError("이전 상태를 읽을 수 없습니다") from None
            motion.edit(body.changes)
            keypack.store(name, motion, source)
            return preview(name, motion)

        return failed(work)

    @app.post("/api/keyposes/{name}/export")
    def export(name: Name):
        def work():
            keypack.edit(name, [])
            return {"folder": str(keypack.folder(name)), "files": sorted(f for f in FILES if (keypack.folder(name) / f).is_file())}

        return failed(work)

    @app.get("/api/keyposes/{name}/files/{file}")
    def download(name: Name, file: Literal[*sorted(FILES)]):
        path = keypack.folder(name) / file
        if not path.is_file():
            raise HTTPException(404, "먼저 파일 만들기를 실행하세요.")
        return FileResponse(path, filename=f"{name}_{file}")
