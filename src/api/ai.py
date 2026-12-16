"""AI review routes. Nothing leaves the PC until /api/ai/run is called for a prepared sheet."""

import base64
import json
import uuid
from pathlib import Path
from typing import Literal

import av
import numpy as np
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from src.ai import providers, review
from src.arm.armrig import Cancelled
from src.capture import follow


Name = Literal["codex", "claude", "gemini"]


class Prepared(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    provider: Name = "codex"


def register(app, server):
    """server is the src.api.server module; its DATA is looked up at call time (tests move it)."""

    @app.get("/api/ai/status")
    def ai_status(provider: Name = "codex"):
        return providers.PROVIDERS[provider].status()

    @app.post("/api/ai/install")
    def ai_install(provider: Name = "codex"):
        return providers.PROVIDERS[provider].install()

    @app.post("/api/ai/login")
    def ai_login(provider: Name = "codex"):
        providers.PROVIDERS[provider].login()
        return providers.PROVIDERS[provider].status()

    def build(clip, first, last, cancelled):
        """The crop sheet of source frames first..last (inside the clip's selection)."""
        low, high = max(first, clip.start), min(last, clip.end)
        source = server.raw(clip.video, clip.start, clip.end, clip.backend)["frames"]
        if clip.both:
            raise ValueError("AI 수정은 왼손이나 오른손 하나를 선택했을 때 쓸 수 있습니다.")
        side = clip.side
        seen = follow.counts(source)
        if not seen[side]:
            side = "Left" if side == "Right" else "Right"
        hands = follow.pick(source, side, clip.swaps, clip.any_hand)
        rows = [i for i, row in enumerate(source) if low <= row["frame"] <= high and hands[i]]
        if not rows:
            raise ValueError("선택한 부분에 검출된 손이 없어 AI에게 보낼 장면이 없습니다.")
        span = source[rows[-1]]["time"] - source[rows[0]]["time"]
        count = min(len(rows), review.LIMIT, max(3, round(span / review.STEP) + 1))
        rows = sorted({rows[int(i)] for i in np.linspace(0, len(rows) - 1, count).round()})
        meta = clip.meta()
        wanted = {source[i]["frame"] for i in rows}
        images = {}
        path = server.DATA / Path(meta["url"]).name
        with av.open(str(path), format="mov", options={"protocol_whitelist": "file"}) as video:
            for index, frame in enumerate(video.decode(video=0)):
                if cancelled():
                    raise Cancelled
                if index in wanted:
                    images[index] = frame.to_image()
                if index >= max(wanted):
                    break
        items = [
            {"n": n, "frame": source[i]["frame"], "time": round(source[i]["time"] - meta["times"][clip.start], 3)}
            for n, i in enumerate(rows, 1)
        ]
        key = uuid.uuid4().hex
        folder = server.DATA / "ai"
        folder.mkdir(parents=True, exist_ok=True)
        for old in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)[:-4]:
            old.unlink(missing_ok=True)
            old.with_suffix(".png").unlink(missing_ok=True)
        review.sheet([review.crop(images[source[i]["frame"]], hands[i]["image"]) for i in rows], folder / f"{key}.png")
        server.save(folder / f"{key}.json", {"items": items, "range": [low, high]})
        picture = base64.b64encode((folder / f"{key}.png").read_bytes()).decode()
        return {"id": key, "image": "data:image/png;base64," + picture, "items": items}

    @app.post("/api/ai/prepare")
    async def ai_prepare(clip: server.Clip, request: Request, first: int, last: int):
        return await server.while_connected(request, lambda cancelled: build(clip, first, last, cancelled))

    @app.post("/api/ai/run")
    async def ai_run(body: Prepared, request: Request):
        folder = server.DATA / "ai"
        if not (folder / f"{body.id}.json").is_file():
            raise HTTPException(404, "Prepare the sheet first")
        kept = json.loads((folder / f"{body.id}.json").read_text(encoding="utf-8"))
        items, (low, high) = kept["items"], kept["range"]

        def work(cancelled):
            answer = providers.PROVIDERS[body.provider].ask(review.prompt(items), folder / f"{body.id}.png", review.SCHEMA, cancelled)
            said = {a["n"]: a for a in answer["items"]}
            fixes = []
            for finger in review.FINGERS:
                keys = [
                    [item["frame"], min(said[item["n"]][finger], 100)]
                    for item in items
                    if item["n"] in said and said[item["n"]][finger] >= 0
                ]
                if keys:
                    fixes.append({"start": low, "end": high, "finger": finger, "mode": "keys", "curl": 0, "ref": None, "keys": keys})
            return {"summary": answer["summary"], "fixes": fixes}

        return await server.while_connected(request, work)
