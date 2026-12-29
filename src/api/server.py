import asyncio
import hashlib
import json
import logging
import logging.handlers
import time
import os
import sqlite3
import sys
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal

import av
import numpy as np
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from pydantic import BaseModel, Field
from scipy.spatial.transform import Rotation as R
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.api import ai, keys
from src.arm import armrig
from src.arm import camera
from src.core import composition
from src.arm import fingerfix
from src.export import fbxio
from src.capture import follow
from src.core import motion
from src.core import outputs
from src.arm import reach
from src.core import rig
from src.arm import wristfix
from src.capture import tracking
from src.core import validate
from src.core.errors import INTERNAL, AppError, issue

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / ".data"
MANNEQUIN = ROOT / "assets" / "manny.glb"  # bundled UE5 Manny (SKM_Manny_Simple)
MODEL = ROOT / "hand.task"


@asynccontextmanager
async def lifespan(app):
    DATA.mkdir(exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(DATA / "requests.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s pid=%(process)d %(levelname)s %(message)s"))
    logger = logging.getLogger("handmotion")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.info("server start")
    if os.environ.get("HANDMOTION_OPEN") == "1":
        import webbrowser

        threading.Timer(0.7, webbrowser.open, args=["http://127.0.0.1:8000/"]).start()
    yield
    logger.info("server stop (normal shutdown)")
    logger.removeHandler(handler)
    handler.close()


app = FastAPI(title="HandMotion Studio", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)
origins = [
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1")
    for port in {5173, 8000, int(os.environ.get("UVICORN_PORT", "8000"))}
]
app.add_middleware(
    CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"]
)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
)


class LocalOnly:
    """Plain ASGI, not app.middleware("http"): that one hides client disconnects, which
    while_connected needs to stop abandoned solves."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # localhost and 127.0.0.1 are distinct browser sites. Permit a cross-site
        # preflight only when it names an explicitly allowed local editor origin.
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            if origin not in origins and (
                origin is not None or headers.get("sec-fetch-site") == "cross-site"
            ):
                return await JSONResponse({"detail": "Local clients only"}, 403)(scope, receive, send)
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        # How long each calculation took and how it ended (409: the client stopped waiting).
        began, status = time.monotonic(), "no response"

        async def record(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, record)
        finally:
            log.info("%s %s %.2fs", scope["path"], status, time.monotonic() - began)


app.add_middleware(LocalOnly)


log = logging.getLogger("handmotion")


@app.exception_handler(ValueError)
def invalid(request, exc):
    return JSONResponse({"detail": str(exc)}, 422)


@app.exception_handler(AppError)
def structured(request, exc):
    return JSONResponse({"detail": exc.detail()}, exc.status)


@app.exception_handler(RequestValidationError)
def bad_request(request, exc):
    fields = [
        ".".join(str(p) for p in e["loc"] if p != "body") + ": " + str(e["msg"])
        for e in exc.errors()[:5]
    ]
    return JSONResponse(
        {
            "detail": issue(
                "REQUEST_INVALID",
                "요청 값이 올바르지 않습니다: " + "; ".join(fields),
                "요청",
                "입력값(구간·FPS·강도 등)을 확인하고 다시 시도하세요.",
            ).dump()
        },
        422,
    )


@app.exception_handler(Exception)
def unexpected(request, exc):
    # Never show internals to the user; the log keeps the cause.
    log.error("Unhandled error on %s", request.url.path, exc_info=exc)
    return JSONResponse({"detail": INTERNAL.dump()}, 500)


ID = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(data, allow_nan=False).encode())
    os.replace(f.name, path)


def read(path):
    if not path.is_file():
        raise HTTPException(404, "Missing local asset")
    return json.loads(path.read_bytes())


def ingest(file, extensions, limit=None):
    limit = limit or validate.MAX_RIG_BYTES
    ext = Path(file.filename or "").suffix.lower()
    if ext not in extensions:
        validate.check_upload(file.filename, b"", 1, extensions, limit)
    DATA.mkdir(exist_ok=True)
    size = 0
    head = b""
    with tempfile.NamedTemporaryFile(dir=DATA, delete=False) as f:
        while chunk := file.file.read(1 << 20):
            size += len(chunk)
            head = head or chunk[:64]
            if size > limit:
                break
            f.write(chunk)
    tmp = Path(f.name)
    try:
        validate.check_upload(file.filename, head, size, extensions, limit)
        with tmp.open("rb") as src:
            key = hashlib.file_digest(src, "sha256").hexdigest()
        path = DATA / (key + ext)
        if not path.exists():
            os.replace(tmp, path)
        return key, path
    finally:
        tmp.unlink(missing_ok=True)


@app.get("/api/files/{name}")
def asset(
    name: Annotated[
        str,
        Field(
            pattern=r"^(?:standard\.glb|mannequin\.glb|[0-9a-f]{64}\.(?:mp4|mov|glb))$"
        ),
    ],
):
    path = DATA / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


@app.get("/api/videos/{id}")
def video_meta(id: ID):
    return read(DATA / (id + ".json"))


@app.post("/api/videos")
def upload_video(file: UploadFile):
    key, path = ingest(file, [".mp4", ".mov"], validate.MAX_VIDEO_BYTES)
    meta = DATA / (key + ".json")
    if meta.exists():
        return read(meta)
    times = []
    codec = "unknown"
    try:
        with av.open(
            str(path), format="mov", options={"protocol_whitelist": "file"}
        ) as container:
            if not container.streams.video:
                raise ValueError("No video stream")
            stream = container.streams.video[0]
            codec = stream.codec_context.name
            for frame in container.decode(stream):
                if frame.pts is None:
                    raise ValueError("Missing timestamp")
                if not times:
                    origin = frame.pts
                t = float((frame.pts - origin) * frame.time_base)
                if times and t <= times[-1]:
                    raise ValueError("Invalid timestamps")
                times.append(t)
            if not times:
                raise ValueError("Empty video")
            last = (
                float(frame.duration * frame.time_base)
                if frame.duration
                else 1 / float(stream.average_rate or 30)
            )
            duration = times[-1] + last
            deltas = [b - a for a, b in zip(times, times[1:] + [duration])]
            data = {
                "id": key,
                "url": "/api/files/" + path.name,
                "width": frame.width,
                "height": frame.height,
                "codec": codec,
                "duration": duration,
                "times": times,
                "fps": len(times) / duration,
                "vfr": max(deltas) - min(deltas) > 1.01 * float(stream.time_base),
            }
    except (av.error.FFmpegError, ValueError) as e:
        raise ValueError(f"{codec} frame {len(times)}: {e}. Try H.264 MP4.") from e
    save(meta, data)
    return data


class Span(BaseModel):
    video: ID
    start: int = Field(ge=0)
    end: int
    backend: Literal["auto", "mediapipe", "legacy"] = "auto"

    def meta(self):
        data = video_meta(self.video)
        if not self.start <= self.end < len(data["times"]):
            raise ValueError("Invalid inclusive range")
        return data


def database(video, backend="auto"):
    from importlib.metadata import version

    detector = Path(tracking.default_detector(ROOT))
    tag = hashlib.sha256(
        MODEL.read_bytes()
        + version("mediapipe").encode()
        + backend.encode()
        + (detector.read_bytes() if backend == "auto" and detector.exists() else b"")
        + b"tracking-3"
    ).hexdigest()[:16]
    db = sqlite3.connect(DATA / f"{video}-{tag}.sqlite", timeout=20)
    db.execute(
        "CREATE TABLE IF NOT EXISTS observations (i INTEGER PRIMARY KEY, hands TEXT)"
    )
    return db


jobs = {}
pool = ThreadPoolExecutor(max_workers=1)


def detector(backend="auto"):
    # MediaPipe imports matplotlib even for headless inference. A restricted
    # worker may have no writable user profile. Respect explicit overrides.
    os.environ.setdefault("MPLCONFIGDIR", str(DATA / "matplotlib"))
    return tracking.Tracker(MODEL, backend, tracking.default_detector(ROOT))


def detect(engine, index, frame, times):
    return engine.detect(index, times[index] * 1000, frame.to_ndarray(format="rgb24"))


def analyze(span, info, cancel):
    try:
        with closing(database(span.video, span.backend)) as db:
            cached = {
                i
                for (i,) in db.execute(
                    "SELECT i FROM observations WHERE i BETWEEN ? AND ?",
                    (span.start, span.end),
                )
            }
            info.update(done=len(cached), cached=len(cached))
            if len(cached) < info["total"] and not cancel.is_set():
                meta = span.meta()
                times = meta["times"]
                path = DATA / Path(meta["url"]).name
                with (
                    detector(span.backend) as engine,
                    av.open(
                        str(path), format="mov", options={"protocol_whitelist": "file"}
                    ) as src,
                ):
                    for i, frame in enumerate(src.decode(video=0)):
                        if cancel.is_set() or i > span.end:
                            break
                        if i < span.start or i in cached:
                            continue
                        with db:
                            db.execute(
                                "INSERT OR REPLACE INTO observations VALUES (?,?)",
                                (i, json.dumps(detect(engine, i, frame, times))),
                            )
                        info["done"] += 1
        if cancel.is_set():
            info["status"] = "cancelled"
        elif info["done"] == info["total"]:
            info["status"] = "complete"
        else:
            raise ValueError("Unexpected end of video")
    except Exception as e:  # noqa: BLE001 - expose native worker failures to polling clients
        info.update(status="error", error=str(e))


@app.post("/api/track")
def track(span: Span):
    span.meta()
    key = uuid.uuid4().hex
    info = {
        "id": key,
        "status": "running",
        "done": 0,
        "cached": 0,
        "total": span.end - span.start + 1,
    }
    cancel = threading.Event()
    jobs[key] = info, cancel
    pool.submit(analyze, span, info, cancel)
    return info.copy()


@app.get("/api/jobs/{id}")
def job(id: ID):
    if id not in jobs:
        raise HTTPException(404)
    return jobs[id][0].copy()


@app.delete("/api/jobs/{id}")
def cancel_job(id: ID):
    job(id)
    jobs[id][1].set()
    return job(id)


def suggested(frames):
    seen = follow.counts(frames)
    return max(("Right", "Left"), key=lambda k: seen[k]) if any(seen.values()) else None


@app.get("/api/raw/{video}")
def raw(
    video: ID,
    start: int,
    end: int,
    backend: Literal["auto", "mediapipe", "legacy"] = "auto",
):
    if start < 0:
        raise ValueError("Invalid start")
    meta = Span(video=video, start=start, end=end).meta()
    t = meta["times"] + [meta["duration"]]
    with closing(database(video, backend)) as db:
        rows = db.execute(
            "SELECT i,hands FROM observations WHERE i BETWEEN ? AND ? ORDER BY i",
            (start, end),
        )
        frames = [
            {
                "frame": i,
                "time": t[i],
                "duration": t[i + 1] - t[i],
                "hands": json.loads(h),
            }
            for i, h in rows
        ]
    if len(frames) != end - start + 1:
        raise HTTPException(409, "Track this range first")
    return {
        "video": video,
        "frames": frames,
        "sides": follow.counts(frames),
        "suggested_side": suggested(frames),
        "tracking": tracking.summary(frames, backend),
        "image": "normalized screen xyz",
        "world": "hand-centered meters",
    }


Side = Literal["Right", "Left"]


def load_rig(key):
    path = DATA / (key + ".glb")
    if key == "standard":
        DATA.mkdir(exist_ok=True)
        data = motion.standard_glb()
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)  # refreshed whenever the built-in rig changes
    elif key == "mannequin" and not path.exists() and MANNEQUIN.is_file():
        DATA.mkdir(exist_ok=True)
        path.write_bytes(MANNEQUIN.read_bytes())  # a user's own mannequin.glb is left alone
    if not path.exists():
        raise HTTPException(404, "Rig missing")
    data = path.read_bytes()
    doc, blob, _ = validate.require_valid(data)
    try:
        return rig.Rig(doc), doc, blob
    except (IndexError, KeyError, AttributeError, TypeError, ValueError) as e:
        raise AppError(
            issue(
                "RIG_PARSE_FAILED",
                "리그의 본 계층을 읽을 수 없습니다.",
                path.name,
                "리그를 GLB 2.0으로 다시 내보내거나 기본 손을 사용하세요.",
                "standard",
            )
        ) from e


def describe(r, m, side):
    """Arm chain, ambiguous roles and hand/arm connection for the mapping UI."""
    return {
        "arm": r.arm(side),
        "ambiguous": r.ambiguous(side, m),
        "structure": r.structure(side, m),
    }


@app.get("/api/rigs/{id}")
def rig_info(id: ID, report=None):
    r, doc, _ = load_rig(id)
    m = r.auto()
    path = DATA / (id + ".glb")
    _, _, check, _ = validate.check_glb(path.read_bytes())
    out = {
        "animations": composition.animations(doc),
        "id": id,
        "url": f"/api/files/{id}.glb",
        "nodes": r.info,
        "mapping": m,
        "validation": check,
        "source": "fbx" if (DATA / (id + ".fbx")).is_file() else "glb",
        **describe(r, m, "Right"),
    }
    if report:
        out["conversion"] = report
    return out


@app.post("/api/rigs")
def upload_rig(file: UploadFile):
    key, path = ingest(file, [".glb", ".fbx"])
    report = None
    if path.suffix == ".fbx":
        # FBX is read by a headless Blender and kept as the GLB the rest of the flow uses.
        glb, report = fbxio.read_fbx(path.read_bytes(), DATA, find_blender)
        target = DATA / (key + ".glb")
        if not target.exists():
            target.write_bytes(glb)
    try:
        return rig_info(key, report)
    except AppError:
        # An unusable rig is not kept around.
        (DATA / (key + ".glb")).unlink(missing_ok=True)
        path.unlink(missing_ok=True) if path.suffix == ".fbx" else None
        raise


class Mapping(BaseModel):
    rig: ID = "standard"
    mapping: dict[str, int] = {}
    locked: list[str] = []
    side: Side = "Right"


@app.post("/api/map")
def remap(req: Mapping):
    r, _, _ = load_rig(req.rig)
    side = req.side
    m = r.auto(side, req.mapping, req.locked)
    return {"mapping": m, "errors": r.errors(m, side), **describe(r, m, side)}


@app.post("/api/rigs/{id}/check")
def check_rig(id: ID):
    """Pre-flight report for a stored rig (the same one upload returns)."""
    path = DATA / (id + ".glb")
    if not path.is_file() and id != "standard":
        raise HTTPException(404, "Rig missing")
    return rig_info(id)["validation"]


@app.get("/api/capabilities")
def capabilities():
    blender = find_blender()
    return {
        "blender": {
            "available": bool(blender),
            "version": fbxio.version(blender) if blender else None,
            "install": fbxio.INSTALL,
        },
        "fbx_import": bool(blender),
        "fbx_export": bool(blender),
        "fbx_presets": list(fbxio.PRESETS),
        "mannequin_available": MANNEQUIN.is_file() or (DATA / "mannequin.glb").is_file(),
        "limits": {
            "rig_mb": validate.MAX_RIG_BYTES // 2**20,
            "video_mb": validate.MAX_VIDEO_BYTES // 2**20,
            "bones": validate.BONE_LIMIT,
        },
    }


class Clip(Span):
    composite: composition.Composite | None = None
    side: Side = "Right"
    rig: ID = "standard"
    mapping: dict[str, int] | None = None
    selected: list[str] = Field(default_factory=lambda: rig.ROLES.copy(), min_length=1)
    reference: int | None = None
    fps: Literal[24, 30, 60] = 60
    smoothing: float = Field(default=0.2, ge=0, le=1)
    gap: Literal["hold", "rest"] | None = None
    swaps: list[tuple[int, int]] = []
    any_hand: bool = True
    arm: armrig.ArmOptions = armrig.ArmOptions(enabled=True)
    strict: bool = False
    fbx_preset: Literal["default", "ue5"] = "default"
    outliers: float = Field(default=0.5, ge=0, le=1)
    denoise: float = Field(default=0.4, ge=0, le=1)
    gap_limit_ms: int = Field(default=2000, ge=0, le=2000)
    both: bool = False
    mapping_left: dict[str, int] | None = None
    edge_hold: bool = True
    # How the wrist orientation reaches the rig. "absolute": the observed palm
    # orientation, mapped through the camera setup below, from the very first frame.
    # "relative": the old turn-since-the-reference-frame output (frame 0 = rest pose).
    orientation: Literal["absolute", "relative"] = "absolute"
    # Where the camera was: "first_person" looks the way the character looks (eyes or
    # behind them), "third_person" faces the character. "auto" follows arm.first_person.
    view: Literal["auto", "first_person", "third_person"] = "auto"
    roll: float = Field(default=0.0, ge=-180, le=180, allow_inf_nan=False)
    pitch: float = Field(default=0.0, ge=-90, le=90, allow_inf_nan=False)
    # Mirror the picture. "auto" mirrors when most of the used hand's labels are the
    # opposite hand of the rig side (the hand shape is then the wrong way round).
    mirror: Literal["auto", "off", "on"] = "auto"
    # The player's wrist correction: a rotation [x, y, z, w] in rig world axes that is
    # multiplied onto the tracked wrist orientation of every frame (see wristfix.py).
    wrist_offset: list[Annotated[float, Field(allow_inf_nan=False)]] | None = Field(
        default=None, min_length=4, max_length=4
    )
    # Position correction: metres in rig world axes added to the wrist target of the arm IK
    # (needs arm tracking). At most 1 m so a typo cannot throw the arm across the scene.
    wrist_shift: list[Annotated[float, Field(allow_inf_nan=False, ge=-1, le=1)]] | None = Field(
        default=None, min_length=3, max_length=3
    )
    # Finger correction (positive closes the finger, negative opens it), see fingerfix.py:
    # `finger_curls` is degrees of extra curl per finger (thumb, index, middle, ring, pinky; the
    # joints of one finger move together), `finger_curl` is added to every finger on top.
    finger_curl: float = Field(default=0.0, ge=-90, le=90, allow_inf_nan=False)
    finger_curls: (
        dict[
            Literal["thumb", "index", "middle", "ring", "pinky"],
            Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)],
        ]
        | None
    ) = None
    finger_ranges: list[fingerfix.FingerRange] = Field(default_factory=list, max_length=64)
    # fingers whose joints bend together instead of each as tracked
    linked_fingers: list[Literal["thumb", "index", "middle", "ring", "pinky"]] = Field(default_factory=list, max_length=5)
    # no sideways, backward or twisting finger joints (both hands too), except in `finger_free`
    finger_lock: bool = False
    finger_free: list[fingerfix.FreeRange] = Field(default_factory=list, max_length=32)


def side_mapping(clip, r, side):
    """Bone mapping of one hand. Both-hands mode: `mapping` is the right hand, `mapping_left` the left."""
    given = clip.mapping_left if clip.both and side == "Left" else clip.mapping
    m = given if given is not None else r.auto(side)
    if errors := r.errors(m, side, clip.selected):
        raise HTTPException(422, errors)
    return m


def mirrored_hand(hand):
    """A hand as seen in the horizontally flipped picture: world x and image x negated."""
    out = dict(hand)
    out["world"] = rig.mirror_points(hand["world"])
    if hand.get("image"):
        out["image"] = [[1 - x, y, z] for x, y, z in hand["image"]]
    return out


def mirror_decision(clip, side, hands):
    """(mirror?, note). The hand label is the only chirality cue; it is not verified."""
    used = [h for h in hands.values() if h]
    wrong = sum(h["side"] != side for h in used)
    if clip.mirror != "auto":
        return clip.mirror == "on", None
    if not used or not wrong:
        return False, None
    if wrong * 2 > len(used):
        return True, (
            f"사용한 손 {len(used)}프레임 중 {wrong}프레임의 라벨이 리그 {SIDE_KO[side]}과 반대라 "
            "영상을 좌우 반전해 처리합니다 (라벨 기반 추정, 검증 불가)"
        )
    return False, (
        f"{wrong}프레임은 손 라벨이 리그 {SIDE_KO[side]}과 다르지만 다수가 일치해 반전하지 않았습니다"
    )


def camera_view(clip, r, m, side):
    """(camera->rig matrix or None, camera tilt matrix, note) for absolute wrist rotation."""
    # Composition blends the tracked wrist into a base animation's own local rotations,
    # which only makes sense as the old turn from the rest pose.
    if clip.orientation != "absolute" or clip.composite:
        return None, None, None
    axes, source = camera.body_axes(r, m, side)
    kind = (
        clip.view
        if clip.view != "auto"
        else ("first_person" if clip.arm.first_person else "third_person")
    )
    note = f"손목 회전은 영상 속 실제 손바닥 방향을 쓰며 카메라는 {'1인칭(캐릭터 시선과 같은 방향)' if kind == 'first_person' else '3인칭(캐릭터를 마주 봄)'}으로 가정했습니다"
    if source != "rig":
        note += " (몸 축을 리그에서 읽지 못해 glTF 기본 축 사용)"
    if not clip.roll and not clip.pitch:
        note += ". 카메라 기울기(롤·피치)는 영상만으로 알 수 없어 0으로 둡니다"
    return (
        camera.camera_to_rig(axes, kind, clip.roll, clip.pitch),
        camera.camera_tilt(clip.roll, clip.pitch),
        note,
    )


def hand_rows(clip, r, side, m, frames, hands, warnings, pick_side=None):
    """Solve one hand's rotations for every frame. hands maps frame -> detected hand or None."""
    flip, note = mirror_decision(clip, side, hands)
    if note:
        warnings.append(note)
    if flip:
        hands = {k: mirrored_hand(h) if h else h for k, h in hands.items()}
    view, _tilt, view_note = camera_view(clip, r, m, side)
    if view_note:
        warnings.append(view_note)

    def points(row):
        hand = hands.get(row["frame"])
        return hand["world"] if hand else None

    if clip.reference is None:
        ref = next((points(f) for f in frames if points(f)), None)
        if ref:
            ref = rig.neutral(ref)
        warnings.append("손가락을 편 손을 기준 자세로 썼습니다")
    else:
        one = raw(clip.video, clip.reference, clip.reference, clip.backend)["frames"]
        if clip.both:
            hand = follow.pick_both(one, clip.swaps)[0][side]
        else:
            hand = follow.pick(one, pick_side or side, clip.swaps, clip.any_hand)[0]
        ref = hand["world"] if hand else None
        if ref is not None and flip:
            ref = rig.mirror_points(ref)
    if ref is None:
        raise ValueError("No detected hand at reference")
    try:
        solver = rig.Solver(r, m, clip.selected, ref, view)
    except ValueError as e:
        raise AppError(
            issue(
                "RIG_SCALE_UNSUPPORTED",
                "손 본에 음수(미러)·비균일 스케일이나 전단이 있어 회전을 계산할 수 없습니다.",
                "선택한 손 본",
                "Blender에서 스케일을 적용(Ctrl+A > Scale)한 뒤 다시 내보내거나, 수치 모드(JSON)로 저장하세요.",
                "numeric",
                detail=str(e),
            )
        ) from e
    if view is not None and not solver.absolute:
        warnings.append(
            "손바닥 기준(index1·middle1·pinky1) 본이 없어 손목은 첫 프레임 기준 상대 회전으로 출력합니다"
        )
    size = clip.meta() if clip.arm.enabled else None
    if size and not (size.get("width") and size.get("height")):
        size = None
    rows = []
    for src in frames:
        row = {k: v for k, v in src.items() if k != "hands"}
        p = points(src)
        if size:
            hand = hands.get(src["frame"])
            row["position"] = armrig.estimate(hand, size["width"], size["height"])
            row["hand_length"] = armrig.hand_length(hand) if hand else None
        try:
            row["rotations"] = solver.solve(p) if p else None
        except ValueError:
            warnings.append(f"{row['frame']}번 프레임은 손 축을 계산할 수 없습니다")
            row["rotations"] = None
        row["absolute"] = solver.absolute
        rows.append(row)
    return rows


def poses(clip, r, side=None):
    """(mapping, rows, warnings) for one hand. In both-hands mode `side` picks which one."""
    side = side or clip.side
    if len(set(clip.selected)) != len(clip.selected):
        raise ValueError("Duplicate selected role")
    m = side_mapping(clip, r, side)
    frames = raw(clip.video, clip.start, clip.end, clip.backend)["frames"]
    warnings = []
    side_used = side
    if clip.both:
        picks = follow.pick_both(frames, clip.swaps)
        hands = {f["frame"]: p[side] for f, p in zip(frames, picks)}
    else:
        seen = follow.counts(frames)
        other = "Left" if clip.side == "Right" else "Right"
        if not seen[clip.side] and seen[other]:
            side_used = other
            warnings.append(
                f"{SIDE_KO[clip.side]}이 검출되지 않아 검출된 {SIDE_KO[other]}을 씁니다"
            )
        hands = {
            f["frame"]: h
            for f, h in zip(
                frames, follow.pick(frames, side_used, clip.swaps, clip.any_hand)
            )
        }
    return m, hand_rows(clip, r, side, m, frames, hands, warnings, side_used), warnings


@app.post("/api/poses")
def preview(clip: Clip):
    m, frames, warnings = poses(clip, load_rig(clip.rig)[0])
    return {"mapping": m, "frames": frames, "warnings": warnings}


def arm_plan(clip, r, m, side):
    return armrig.ArmPlan(r, m, side, clip.arm.forearm, clip.arm.skip)


def rest_of(r, m, keys):
    return np.array(
        [R.from_matrix(rig.orientation(r.local[m[k]])).as_quat() for k in keys]
    )


def calculate(clip, r, doc, blob, with_arm=False, side=None):
    side = side or clip.side
    m, rows, warnings = poses(clip, r, side)
    rest = rest_of(r, m, clip.selected)
    result = motion.process(rows, clip, rest, warnings)
    # Keep the legacy settings payload. Both controls remain in the cache key.
    result["settings"]["arm"].pop("twist_bones", None)
    result["settings"]["arm"].pop("wrist_travel_mm", None)
    for key in ("elbow_deg", "elbow_ranges"):
        if not result["settings"]["arm"].get(key):
            result["settings"]["arm"].pop(key, None)
    if clip.composite:
        composition.compose(doc, blob, m, result, clip.composite, rest)
    arm = None
    fix = None
    # Hand corrections are for a single hand: not with both hands (API.md), not with a composite.
    asked = (
        clip.wrist_offset is not None
        or (clip.wrist_shift is not None and any(clip.wrist_shift))
        or clip.finger_curl
        or any((clip.finger_curls or {}).values())
        or clip.finger_ranges
        or clip.linked_fingers
    )
    if clip.both and asked and side == clip.side:
        warnings.append("양손 모드에서는 손 보정(손목 회전·위치, 손가락 구부림)을 적용하지 않습니다")
    mine = side == clip.side and not clip.composite and not clip.both
    if mine and clip.finger_ranges:
        meta = clip.meta()
        fingerfix.apply_ranges(
            r, m, side, clip.finger_ranges, result["frames"], meta["times"], meta["times"][clip.start]
        )
    if not clip.composite:  # a composite keeps the base animation's own poses
        if clip.finger_lock:
            meta = clip.meta()
            free = fingerfix.freedom(clip.finger_free, result["frames"], meta["times"], meta["times"][clip.start])
            fingerfix.lock_sideways(r, m, side, result["frames"], free)
        fingerfix.keep_forward(r, m, side, result["frames"], clip.linked_fingers if mine else (), clip.finger_lock)
    if mine:
        curl = fingerfix.build(
            r, m, side, fingerfix.per_finger(clip.finger_curl, clip.finger_curls), clip.finger_lock
        )
        if curl is not None:
            held = {}
            for f in result["frames"]:
                if not f.get("rotations"):
                    continue
                for role in clip.selected:
                    if role == "wrist" or role not in curl.joints:
                        continue
                    rot, was, extra = curl.apply_detail(role, R.from_quat(f["rotations"][role]))
                    if extra:
                        # degrees really added to this joint in this sample (after the joint limits)
                        f.setdefault("finger_applied", {})[role] = round(extra, 4)
                    f["rotations"][role] = rot.as_quat().tolist()
                    f["axes"][role] = rot.as_matrix().T.tolist()
                    finger = fingerfix.finger_of(role)
                    held[finger] = held.get(finger, 0) + was
            if any(held.values()):
                warnings.append(fingerfix.describe(held))
            fingerfix.keep_forward(r, m, side, result["frames"], lock=clip.finger_lock)
    shift = None
    if clip.wrist_shift is not None and mine and any(clip.wrist_shift):
        shift = np.asarray(clip.wrist_shift, float)
    if clip.wrist_offset is not None and mine:
        fix = wristfix.build(r, m, clip.wrist_offset)
    if clip.arm.enabled and not clip.composite:
        try:
            plan = arm_plan(clip, r, m, side)
            state = None
            if mine:
                # Reuse the just-computed source poses for the first drag.
                # track rewrites wrist channels, so snapshot those beforehand.
                with REACH_LOCK:
                    ctx = reach_context(clip, (r, m, rows, result["frames"], plan))
                state = preview_state(ctx, clip)
            if fix is not None:
                fix = wristfix.build(r, m, clip.wrist_offset, plan.e)
            arm = armrig.track(
                plan,
                m,
                rows,
                result["frames"],
                clip.arm,
                clip.smoothing,
                clip.gap,
                warnings,
                camera.camera_tilt(clip.roll, clip.pitch),
                fix,
                shift,
                state=state,
            )
            if state is not None and state.segments:
                if fix is None:
                    neutral = wristfix.WristFix(r, m, R.identity(), plan.e)
                    state.roll_ranges = neutral.roll_ranges(result["frames"])
                ctx.roll_bounds = (tuple(clip.wrist_shift or []), state.roll_ranges)
            fix = None  # the arm track already added it under the animated forearm
            if not plan.alignment["aligned"]:
                warnings.append(
                    "손 가지 루트가 전완 끝과 정확히 겹치지 않습니다. 손목 위치를 기준으로 팔을 맞춥니다"
                )
        except AppError as e:
            if e.issue.code not in ("ARM_ROLES_MISSING",):
                raise
            warnings.append(e.issue.message + " 팔은 정지 자세로 둡니다")
    elif clip.arm.enabled:
        warnings.append("기존 애니메이션 합성 중에는 손목 위치 추적을 쓰지 않습니다")
    if shift is not None and arm is None:
        warnings.append("위치 보정은 팔 추적을 켜야 반영됩니다(팔 본이 연결되어 있어야 합니다)")
    if fix is not None:
        held = 0
        for f in result["frames"]:
            wrist = (f.get("rotations") or {}).get("wrist")
            if wrist is None:
                continue
            rot, was = fix.apply(R.from_quat(wrist))
            f["rotations"]["wrist"] = rot.as_quat().tolist()
            f["axes"]["wrist"] = rot.as_matrix().T.tolist()
            held += was
        if held:
            warnings.append(wristfix.describe(held))
    if with_arm:
        return m, result, arm
    return m, result


SIDE_KO = {"Right": "오른손", "Left": "왼손"}


def stance_arm(r, side, raised, mapping=None, count=1):
    m = (
        r.auto(side)
        if mapping is None or r.errors(mapping, side, ["wrist"])
        else mapping
    )
    try:
        plan = armrig.ArmPlan(r, m, side)
        return armrig.stance(plan, raised, count)
    except AppError as e:
        if e.issue.code not in ("ARM_ROLES_MISSING", "ARM_FOREARM_NOT_CHILD"):
            raise
        return None


class Stance(BaseModel):
    rig: ID = "standard"
    active: list[Side] = Field(default_factory=lambda: ["Right", "Left"], max_length=2)
    mapping: dict[str, int] | None = None
    mapping_left: dict[str, int] | None = None


@app.post("/api/stance")
def ready_stance(body: Stance):
    r, _, _ = load_rig(body.rig)
    arms = []
    for side, mapping in (("Right", body.mapping), ("Left", body.mapping_left)):
        arm = stance_arm(r, side, side in body.active, mapping)
        if arm:
            arms.append(armrig.to_json(arm))
    return {"arms": arms}


def offhand_arm(clip, r, active, count=1):
    if (
        not (clip.arm.enabled and clip.arm.first_person and clip.arm.strength)
        or clip.composite
    ):
        return None
    side = next((side for side in SIDE_KO if side not in active), None)
    if side is None:
        return None
    mapping = (
        (clip.mapping_left if side == "Left" else clip.mapping) if clip.both else None
    )
    return stance_arm(r, side, False, mapping, count)


def both_hands(clip, r, doc, blob):
    """{side: (mapping, result, arm)} for each detected hand. A side that never appears is
    skipped with a note: it gets no tracks, so the rig keeps its default pose there."""
    if clip.composite:
        raise ValueError("양손 모드에서는 기존 애니메이션 합성을 쓸 수 없습니다")
    frames = raw(clip.video, clip.start, clip.end, clip.backend)["frames"]
    picks = follow.pick_both(frames, clip.swaps)
    parts, notes = {}, []
    for side in ("Right", "Left"):
        if any(p[side] for p in picks):
            parts[side] = calculate(clip, r, doc, blob, with_arm=True, side=side)
        else:
            if offhand_arm(clip, r, [s for s in SIDE_KO if s != side]):
                notes.append(
                    f"{SIDE_KO[side]}이 영상에서 검출되지 않아 팔을 내린 자세로 둡니다"
                )
            else:
                notes.append(
                    f"{SIDE_KO[side]}이 영상에서 검출되지 않아 기본 자세로 둡니다"
                )
    if not parts:
        raise ValueError("No detected hand")
    return parts, notes


REACH_CACHE = {}  # clip setup (without the corrections) -> reach.Context
REACH_CACHE_SIZE = 4
REACH_LOCK = threading.Lock()


def reach_context(clip, prepared=None):
    """The cached clip setup (hand poses, plan, filtered frames) shared by /api/reach and /api/arm_preview. None without arm roles.
    Call with REACH_LOCK held."""
    key = (DATA, "wrist_travel_mm" in clip.arm.model_fields_set, clip.model_dump_json(
        exclude={"wrist_offset", "wrist_shift", "finger_curl", "finger_curls", "finger_ranges", "linked_fingers", "finger_lock", "finger_free", "composite", "frame"}
    ))
    ctx = REACH_CACHE.pop(key, None)
    if ctx is None:
        if prepared is None:
            r = load_rig(clip.rig)[0]
            m, rows, warnings = poses(clip, r, clip.side)
            frames = motion.process(rows, clip, rest_of(r, m, clip.selected), warnings)["frames"]
            try:
                plan = arm_plan(clip, r, m, clip.side)
            except AppError as e:
                if e.issue.code != "ARM_ROLES_MISSING":
                    raise
                return None
        else:
            r, m, rows, frames, plan = prepared
        samples = [dict(time=f["time"], missing=f["missing"],
                        rotations={"wrist": f["rotations"]["wrist"]}
                        if "wrist" in (f.get("rotations") or {}) else {}) for f in frames]
        ctx = reach.Context(
            plan, m, rows, samples, clip.arm, clip.smoothing, clip.gap,
            camera.camera_tilt(clip.roll, clip.pitch),
        )
        ctx.rig = r
    REACH_CACHE[key] = ctx  # most recent last
    while len(REACH_CACHE) > REACH_CACHE_SIZE:
        REACH_CACHE.pop(next(iter(REACH_CACHE)))
    return ctx


async def while_connected(request, work):
    """Run work(cancelled) in a worker thread and stop it once the client has given up.

    A gizmo drag replaces its requests many times a second. Left running, the abandoned ones
    keep REACH_LOCK and the CPU, and the editor looks disconnected for minutes.
    """
    gone = threading.Event()
    task = asyncio.ensure_future(run_in_threadpool(work, gone.is_set))
    while not task.done():
        if await request.is_disconnected():
            gone.set()
        await asyncio.wait([task], timeout=0.05)
    try:
        return task.result()
    except armrig.Cancelled:
        raise HTTPException(status_code=409, detail="superseded by a newer preview request") from None


@contextmanager
def reach_lock(cancelled):
    """REACH_LOCK, but an abandoned request leaves the queue instead of waiting its turn."""
    while not REACH_LOCK.acquire(timeout=0.05):
        if cancelled():
            raise armrig.Cancelled
    try:
        if cancelled():
            raise armrig.Cancelled
        yield
    finally:
        REACH_LOCK.release()


class PreviewClip(Clip):
    frame: int = Field(default=0, ge=0)  # output sample whose arm pose is wanted


def preview_state(ctx, clip):
    state = armrig.TrackState(any("wrist" in f["rotations"] for f in ctx.frames))
    shift, bounds = ctx.roll_bounds
    if shift == tuple(clip.wrist_shift or []):
        state.roll_ranges = bounds
    return state


class ArmPreview:
    """Solved prefix and its continuation state, for exactly one offset/shift."""

    def __init__(self, ctx, clip):
        plan, m, *_ = ctx.args
        self.fix = wristfix.build(ctx.rig, m, clip.wrist_offset, plan.e)
        self.shift = np.asarray(clip.wrist_shift) if any(clip.wrist_shift or []) else None
        self.state = preview_state(ctx, clip)
        self.shift_key = tuple(clip.wrist_shift or [])
        self.samples = []
        self.lock = threading.Lock()

    def extend(self, ctx, end):
        plan, m, rows, options, smoothing, gap, tilt = ctx.args
        # Keep the entire source for zero-phase filters. Only the chronological
        # IK pass is incremental. No finger or axis data needs copying.
        frames = [dict(f, axes={}, rotations=f["rotations"].copy())
                  for f in ctx.frames[len(self.samples):end]]
        self.state.source = ctx.frames
        self.state.sample_stats = []
        arm = armrig.track(plan, m, rows, frames, options, smoothing, gap, [], tilt,
                           self.fix, self.shift, state=self.state)
        if self.state.roll_ranges is not None:
            ctx.roll_bounds = (self.shift_key, self.state.roll_ranges)
        data = armrig.to_json(arm)
        poses = data.pop("frames")
        data.pop("correction", None)
        for f, pose, stats in zip(frames, poses, self.state.sample_stats):
            self.samples.append((dict(data, frames=[pose]), f["rotations"].get("wrist"), stats))

    def at(self, ctx, i, cancel=None):
        with self.lock:
            self.state.cancel = cancel
            if i >= len(self.samples):
                self.extend(ctx, i + 1)
                if ctx.args[5] == "hold" and self.state.last is None and i+1 < len(ctx.frames):
                    # A leading hold takes the first future valid sample.
                    self.samples.clear()
                    self.state = armrig.TrackState(self.state.has_wrist, roll_ranges=self.state.roll_ranges, cancel=cancel)
                    self.extend(ctx, len(ctx.frames))
            arm, wrist, (limited, sample, held) = self.samples[i]
            arm = dict(arm, limited=int(limited))
            if sample is not None:
                arm["correction"] = armrig.correction_summary(self.fix, [sample], int(held))
            return {"frame": i, "arm": arm, "wrist": wrist}


@app.post("/api/arm_preview")
async def arm_preview(clip: PreviewClip, request: Request):
    return await while_connected(request, lambda cancelled: solve_preview(clip, cancelled))


def solve_preview(clip, cancelled):
    """One exact sample of the corrected arm, including earlier IK history."""
    if not clip.arm.enabled or clip.both or clip.composite:
        return {"arm": None}
    with reach_lock(cancelled):
        ctx = reach_context(clip)
        if ctx is None:
            return {"arm": None}
        i = min(clip.frame, len(ctx.frames) - 1)
        key = (tuple(clip.wrist_offset or []), tuple(clip.wrist_shift or []))
        preview = ctx.previews.pop(key, None) or ArmPreview(ctx, clip)
        ctx.previews[key] = preview
        if len(ctx.previews) > 3:
            ctx.previews.pop(next(iter(ctx.previews)))
        # Only the newest value matters while the user drags: an older value's history solve is abandoned.
        ctx.latest_preview = key
    try:
        return preview.at(ctx, i, lambda: cancelled() or ctx.latest_preview != key)
    except armrig.Cancelled:
        with REACH_LOCK:  # its solver state stopped half way: drop it rather than reuse it
            if ctx.previews.get(key) is preview:
                del ctx.previews[key]
        raise


@app.post("/api/reach")
async def reach_of_shift(clip: Clip, request: Request):
    return await while_connected(request, lambda cancelled: solve_reach(clip, cancelled))


def solve_reach(clip, cancelled):
    """The wrist position correction the arm can actually follow (see reach.py).

    Scales the requested vector along its original ray. Without arm tracking, with two
    hands or a composite nothing limits it: the request comes back unchanged.
    """
    request = list(clip.wrist_shift or [0.0, 0.0, 0.0])
    plain = {"wrist_shift": request, "requested": request, "limited": False, "arm": False}
    if not any(request) or not clip.arm.enabled or clip.both or clip.composite:
        return plain
    with reach_lock(cancelled):
        ctx = reach_context(clip)
        if ctx is None:
            return plain
        applied, limited = ctx.clamp(request, cancelled)
    return {
        "wrist_shift": applied.tolist(),
        "requested": request,
        "limited": limited,
        "arm": True,
    }


@app.post("/api/axes")
async def solve_axes(clip: Clip, request: Request):
    # A moved slider replaces the request; left running, the old ones slow the new one down.
    def work(cancelled):
        token = armrig.ABANDONED.set(cancelled)
        try:
            return axes(clip)
        finally:
            armrig.ABANDONED.reset(token)

    return await while_connected(request, work)


def axes(clip: Clip):
    r, doc, blob = load_rig(clip.rig)
    if clip.both:
        parts, notes = both_hands(clip, r, doc, blob)
        hands = {}
        for side, (m, result, arm) in parts.items():
            one = dict(result, mapping=m)
            if arm:
                one["arm"] = armrig.to_json(arm)
            hands[side] = one
        out = dict(next(iter(hands.values())), both=True, hands=hands, notes=notes)
        offhand = offhand_arm(clip, r, parts)
    else:
        m, result, arm = calculate(clip, r, doc, blob, with_arm=True)
        out = dict(result, mapping=m)
        out["finger_hinges"] = fingerfix.hinges(r, m, clip.side, clip.finger_lock)
        if arm:
            out["arm"] = armrig.to_json(arm)
        offhand = offhand_arm(clip, r, [clip.side])
    if offhand:
        out["offhand"] = armrig.to_json(offhand)
    return out


def merge_hands(parts, selected):
    """One result whose rotation keys are prefixed R:/L:, for a single two-hand animation."""
    keys = {}
    mapping = {}
    for side, (m, _, _) in parts.items():
        for k in selected:
            keys[f"{side[0]}:{k}"] = (side, k)
            mapping[f"{side[0]}:{k}"] = m[k]
    first = next(iter(parts.values()))[1]
    frames = []
    for i, f in enumerate(first["frames"]):
        rot = {}
        for key, (side, k) in keys.items():
            rot[key] = parts[side][1]["frames"][i]["rotations"][k]
        frames.append({"time": f["time"], "rotations": rot})
    merged = {k: first[k] for k in ("duration", "fps", "count")}
    merged.update(frames=frames, warnings=[], settings={"selected": list(keys)})
    return mapping, merged


def build_glb(clip):
    """(GLB bytes, report). Gaps are resolved automatically unless clip.strict."""
    r, doc, blob = load_rig(clip.rig)
    nodes = len(doc["nodes"])
    auto = clip.gap is None
    if auto and not clip.strict:
        clip = clip.model_copy(update={"gap": "hold"})
    hands = {}
    if clip.both:
        parts, notes = both_hands(clip, r, doc, blob)
        arms = [a for _, _, a in parts.values() if a]
        warnings = list(notes)
        for side, (m_s, res_s, _) in parts.items():
            if clip.strict and auto and any(f["missing"] for f in res_s["frames"]):
                raise outputs.strict_error(res_s)
            g = outputs.resolve_gaps(
                res_s,
                rest_of(r, m_s, clip.selected),
                clip.gap or "hold",
                res_s["warnings"],
            )
            g["auto"] = auto
            hands[side] = g
            warnings += [f"[{SIDE_KO[side]}] {w}" for w in res_s["warnings"]]
        m, result = merge_hands(parts, clip.selected)
        result["warnings"] = warnings
        gaps = dict(next(iter(hands.values())))
        gaps["missing"] = sum(g["missing"] for g in hands.values())
        active = parts
        hand_channels = len(m)
    else:
        m, result, arm = calculate(clip, r, doc, blob, with_arm=True)
        rest = rest_of(r, m, clip.selected)
        if clip.strict and auto and any(f["missing"] for f in result["frames"]):
            raise outputs.strict_error(result)
        gaps = outputs.resolve_gaps(
            result, rest, clip.gap or "hold", result["warnings"]
        )
        gaps["auto"] = auto
        arms = [arm] if arm else []
        active = [clip.side]
        hand_channels = len(clip.selected)
    if clip.composite:
        data = composition.export(doc, blob, result["composite"])
        channels = 1
    else:
        offhand = offhand_arm(clip, r, active, len(result["frames"]))
        if offhand:
            arms.append(offhand)
        data = motion.animate(
            doc,
            blob,
            m,
            result,
            (lambda buf, times: armrig.combined_channels(buf, times, arms))
            if arms
            else None,
        )
        channels = hand_channels + sum(
            len(a["nodes"]) + (a["translation_node"] is not None) for a in arms
        )
    problems, checked = validate.verify_output(
        data,
        {
            "nodes": nodes,
            "duration": None if clip.composite else result["duration"],
            "fps": clip.fps,
            "channels": channels if not clip.composite else 1,
        },
    )
    if problems:
        raise AppError(
            issue(
                "OUT_VERIFY_FAILED",
                "만든 파일을 다시 읽어 검사했더니 문제가 있습니다: "
                + " / ".join(problems[:3]),
                "출력 GLB",
                "다른 구간이나 FPS로 다시 만들거나, 수치 모드(JSON)로 저장하세요.",
                "numeric",
                problems=problems,
            ),
            500,
        )
    arms_out = arms
    report = {
        "ok": True,
        "gaps": gaps,
        "warnings": result["warnings"],
        "checked": checked,
        "arm": None
        if not arms
        else {
            "limited_frames": sum(x["limited"] for x in arms_out),
            "max_reach_error": max(x["max_reach_error"] for x in arms_out),
            "alignment": arms_out[0]["alignment"],
            "estimated": True,
        },
    }
    if hands:
        report["hands"] = hands
    return data, report


@app.post("/api/glb")
def glb(clip: Clip):
    data, report = build_glb(clip)
    return Response(
        data,
        media_type="model/gltf-binary",
        headers={
            "Content-Disposition": 'attachment; filename="HandMotion.glb"',
            "X-HandMotion-Report": outputs.header(report),
        },
    )


def find_blender():
    return fbxio.find_blender()


@app.post("/api/fbx")
def fbx(clip: Clip):
    """FBX has no pure-Python writer here, so the GLB is converted by a headless Blender."""
    if not find_blender():
        raise fbxio.missing()
    data, report = build_glb(clip)
    out = fbxio.write_fbx(data, DATA, clip.fps, clip.fbx_preset, find_blender)
    report["fbx"] = {"preset": clip.fbx_preset, "bytes": len(out)}
    return Response(
        out,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": 'attachment; filename="HandMotion.fbx"',
            "X-HandMotion-Report": outputs.header(report),
        },
    )


@app.post("/api/blend")
def blend(clip: Clip):
    """A .blend that opens with the animation, frame rate and frame range already set."""
    if not find_blender():
        raise fbxio.missing()
    data, report = build_glb(clip)
    name = f"HandMotion_{'LR' if clip.both else clip.side[0]}_{clip.start}-{clip.end}"
    out = fbxio.write_fbx(data, DATA, clip.fps, "blend", find_blender, name)
    return Response(
        out,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": 'attachment; filename="HandMotion.blend"',
            "X-HandMotion-Report": outputs.header(report),
        },
    )


@app.put("/api/projects/{id}")
def put_project(id: ID, body: dict):
    save(DATA / "projects" / ("project-" + id + ".json"), {"version": 1, "state": body})
    return body


@app.get("/api/projects/{id}")
def get_project(id: ID):
    return read(DATA / "projects" / ("project-" + id + ".json"))["state"]


@app.get("/api/recent")
def recent():
    """Newest saved work first, for "continue where you left off"."""
    files = sorted((DATA / "projects").glob("project-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in files:
        try:
            state = read(p)["state"]
            settings = state.get("settings") or state
            out.append({"id": p.stem[8:], "saved": p.stat().st_mtime, "video": state["video"],
                        "side": settings.get("side"), "start": settings.get("start"), "end": settings.get("end")})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # a damaged or foreign file does not hide the others
        if len(out) == 5:
            break
    return out


@app.get("/api/projects")
def projects():
    return sorted(p.stem[8:] for p in (DATA / "projects").glob("project-*.json"))


def build_info():
    import subprocess

    def git(*args):
        try:
            return subprocess.run(
                ["git", *args],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "sha": git("rev-parse", "--short", "HEAD") or "unknown",
        "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "folder": str(ROOT),
        "backend_default": "auto",
    }


BUILD = build_info()


@app.get("/api/health")
def health():
    return {"ok": MODEL.is_file(), **BUILD}


ai.register(app, sys.modules[__name__])
keys.register(app, sys.modules[__name__])

dist = ROOT / "frontend" / "dist"
class Frontend(StaticFiles):
    """The built editor. The page itself must be re-checked on every load: without a
    Cache-Control header the browser may keep serving an old index.html (and with it an old
    bundle) for a long time after a rebuild. The hashed files under /assets never change."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


if (dist / "index.html").is_file():
    app.mount("/", Frontend(directory=dist, html=True))
else:

    @app.get("/")
    def home():
        return {
            "service": "HandMotion Studio",
            "contract": "/openapi.json",
            "frontend": "Build frontend/dist to enable UI",
        }
