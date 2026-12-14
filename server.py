import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Annotated, Literal

import av
import numpy as np
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from scipy.spatial.transform import Rotation as R
from starlette.middleware.trustedhost import TrustedHostMiddleware

import armrig
import composition
import fbxio
import follow
import motion
import outputs
import rig
import tracking
import validate
from errors import INTERNAL, AppError, issue

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".data"
MODEL = ROOT / "hand.task"


@asynccontextmanager
async def lifespan(app):
    if os.environ.get("HANDMOTION_OPEN") == "1":
        import webbrowser

        threading.Timer(0.7, webbrowser.open, args=["http://127.0.0.1:8000/"]).start()
    yield


app = FastAPI(docs_url=None, redoc_url=None, lifespan=lifespan)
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


@app.middleware("http")
async def local(request: Request, call_next):
    # localhost and 127.0.0.1 are distinct browser sites. Permit a cross-site
    # preflight only when it names an explicitly allowed local editor origin.
    origin = request.headers.get("origin")
    if origin not in origins and (
        origin is not None or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"detail": "Local clients only"}, 403)
    return await call_next(request)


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
    name: Annotated[str, Field(pattern=r"^(standard|[0-9a-f]{64})\.(mp4|mov|glb)$")],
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
    if key == "standard" and not path.exists():
        DATA.mkdir(exist_ok=True)
        path.write_bytes(motion.standard_glb())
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
    side = "Right" if req.rig == "standard" else req.side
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
        "limits": {
            "rig_mb": validate.MAX_RIG_BYTES // 2**20,
            "video_mb": validate.MAX_VIDEO_BYTES // 2**20,
            "bones": validate.BONE_LIMIT,
        },
    }


FINGER_ROLES = [f + str(n) for f in rig.FINGERS for n in (1, 2, 3)]


class Clip(Span):
    composite: composition.Composite | None = None
    side: Side = "Right"
    rig: ID = "standard"
    mapping: dict[str, int] | None = None
    selected: list[str] = Field(default=FINGER_ROLES, min_length=1)
    reference: int | None = None
    fps: Literal[24, 30, 60] = 60
    smoothing: float = Field(default=0.2, ge=0, le=1)
    gap: Literal["hold", "rest"] | None = None
    swaps: list[tuple[int, int]] = []
    any_hand: bool = True
    arm: armrig.ArmOptions = armrig.ArmOptions()
    strict: bool = False
    fbx_preset: Literal["default", "ue5"] = "default"
    outliers: float = Field(default=0.5, ge=0, le=1)
    denoise: float = Field(default=0.4, ge=0, le=1)
    gap_limit_ms: int = Field(default=2000, ge=0, le=2000)
    edge_hold: bool = True


def poses(clip, r):
    side = "Right" if clip.rig == "standard" else clip.side
    if len(set(clip.selected)) != len(clip.selected):
        raise ValueError("Duplicate selected role")
    m = clip.mapping if clip.mapping is not None else r.auto(side)
    if errors := r.errors(m, side, clip.selected):
        raise HTTPException(422, errors)
    frames = raw(clip.video, clip.start, clip.end, clip.backend)["frames"]

    side_used, warnings = clip.side, []
    seen = follow.counts(frames)
    other = "Left" if clip.side == "Right" else "Right"
    if not seen[clip.side] and seen[other]:
        side_used = other
        warnings.append(
            f"No {clip.side} hand detected; using the detected {other} hand"
        )
    picked = {
        f["frame"]: h
        for f, h in zip(
            frames, follow.pick(frames, side_used, clip.swaps, clip.any_hand)
        )
    }

    def points(row):
        hand = picked.get(row["frame"])
        return hand["world"] if hand else None

    if clip.reference is None:
        ref = next((points(f) for f in frames if points(f)), None)
        if ref:
            ref = rig.neutral(ref)
        warnings.append("Using a straightened hand as reference")
    else:
        one = raw(clip.video, clip.reference, clip.reference, clip.backend)["frames"]
        hand = follow.pick(one, side_used, clip.swaps, clip.any_hand)[0]
        ref = hand["world"] if hand else None
    if ref is None:
        raise ValueError("No detected hand at reference")
    try:
        solver = rig.Solver(r, m, clip.selected, ref)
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
    size = clip.meta() if clip.arm.enabled else None
    if size and not (size.get("width") and size.get("height")):
        size = None
    for row in frames:
        p = points(row)
        if size:
            hand = picked.get(row["frame"])
            row["position"] = armrig.estimate(hand, size["width"], size["height"])
            row["hand_length"] = armrig.hand_length(hand) if hand else None
        try:
            row["rotations"] = solver.solve(p) if p else None
        except ValueError:
            warnings.append(f"Invalid axes at {row['frame']}")
            row["rotations"] = None
        del row["hands"]
    return m, frames, warnings


@app.post("/api/poses")
def preview(clip: Clip):
    m, frames, warnings = poses(clip, load_rig(clip.rig)[0])
    return {"mapping": m, "frames": frames, "warnings": warnings}


def arm_plan(clip, r, m):
    side = "Right" if clip.rig == "standard" else clip.side
    return armrig.ArmPlan(r, m, side, clip.arm.forearm, clip.arm.skip)


def calculate(clip, r, doc, blob, with_arm=False):
    m, rows, warnings = poses(clip, r)
    rest = np.array(
        [R.from_matrix(rig.orientation(r.local[m[k]])).as_quat() for k in clip.selected]
    )
    result = motion.process(rows, clip, rest, warnings)
    if clip.composite:
        composition.compose(doc, blob, m, result, clip.composite, rest)
    arm = None
    if clip.arm.enabled and not clip.composite:
        try:
            plan = arm_plan(clip, r, m)
            arm = armrig.track(
                plan,
                m,
                rows,
                result["frames"],
                clip.arm,
                clip.smoothing,
                clip.gap,
                warnings,
            )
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
    if with_arm:
        return m, result, arm
    return m, result


@app.post("/api/axes")
def axes(clip: Clip):
    m, result, arm = calculate(clip, *load_rig(clip.rig), with_arm=True)
    out = dict(result, mapping=m)
    if arm:
        out["arm"] = armrig.to_json(arm)
    return out


def build_glb(clip):
    """(GLB bytes, report). Gaps are resolved automatically unless clip.strict."""
    r, doc, blob = load_rig(clip.rig)
    nodes = len(doc["nodes"])
    auto = clip.gap is None
    if auto and not clip.strict:
        clip = clip.model_copy(update={"gap": "hold"})
    m, result, arm = calculate(clip, r, doc, blob, with_arm=True)
    rest = np.array(
        [R.from_matrix(rig.orientation(r.local[m[k]])).as_quat() for k in clip.selected]
    )
    if clip.strict and auto and any(f["missing"] for f in result["frames"]):
        raise outputs.strict_error(result)
    gaps = outputs.resolve_gaps(result, rest, clip.gap or "hold", result["warnings"])
    gaps["auto"] = auto
    if clip.composite:
        data = composition.export(doc, blob, result["composite"])
        channels = 1
    else:
        extra = (lambda buf, times: armrig.channels(buf, times, arm)) if arm else None
        data = motion.animate(doc, blob, m, result, extra)
        channels = len(clip.selected) + (
            len(arm["nodes"]) + (arm["translation_node"] is not None) if arm else 0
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
    report = {
        "ok": True,
        "gaps": gaps,
        "warnings": result["warnings"],
        "checked": checked,
        "arm": None
        if not arm
        else {
            "limited_frames": arm["limited"],
            "max_reach_error": arm["max_reach_error"],
            "alignment": arm["alignment"],
            "estimated": True,
        },
    }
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


@app.put("/api/projects/{id}")
def put_project(id: ID, body: dict):
    save(DATA / "projects" / ("project-" + id + ".json"), {"version": 1, "state": body})
    return body


@app.get("/api/projects/{id}")
def get_project(id: ID):
    return read(DATA / "projects" / ("project-" + id + ".json"))["state"]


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


dist = ROOT / "frontend" / "dist"
if (dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=dist, html=True))
else:

    @app.get("/")
    def home():
        return {
            "service": "HandMotion Studio",
            "contract": "/openapi.json",
            "frontend": "Build frontend/dist to enable UI",
        }
