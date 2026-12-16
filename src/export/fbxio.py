"""FBX in and out through a headless Blender (there is no pure-Python FBX codec here)."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from src.core.errors import AppError, issue

HERE = Path(__file__).resolve().parent
INSTALL = (
    "Blender(https://www.blender.org/download/, 3.6 이상)를 설치하세요. "
    "설치 위치가 기본값이 아니면 환경 변수 HANDMOTION_BLENDER에 blender 실행 파일 경로를 지정하고 서버를 다시 시작하세요."
)
PRESETS = ("default", "ue5")


def find_blender():
    for candidate in (os.environ.get("HANDMOTION_BLENDER"), shutil.which("blender")):
        if candidate and Path(candidate).is_file():
            return candidate
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432")]
    found = sorted(
        path
        for root in roots
        if root
        for path in Path(root).glob("Blender Foundation/Blender */blender.exe")
    )
    return str(found[-1]) if found else None


def version(blender):
    try:
        done = subprocess.run(
            [blender, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        found = re.search(r"Blender\s+(\d+\.\d+(?:\.\d+)?)", done.stdout)
        return found[1] if found else None
    except (OSError, subprocess.SubprocessError):
        return None


def missing():
    return AppError(
        issue(
            "FBX_BLENDER_MISSING",
            "FBX를 읽거나 쓰려면 Blender가 필요한데 찾지 못했습니다.",
            "서버(이 PC)",
            INSTALL,
            "glb",
        ),
        501,
    )


def run(finder, script, args, timeout=180):
    blender = finder()
    if not blender:
        raise missing()
    try:
        return subprocess.run(
            [
                blender,
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                str(HERE / script),
                "--",
                *map(str, args),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise AppError(
            issue(
                "FBX_TIMEOUT",
                f"Blender 변환이 {timeout}초 안에 끝나지 않았습니다.",
                "Blender 변환",
                "파일이 너무 크거나 Blender가 멈췄을 수 있습니다. 클립 길이나 리그를 줄여 다시 시도하거나 GLB로 저장하세요.",
                "glb",
            ),
            504,
        ) from None
    except OSError:
        raise missing() from None


def read_fbx(data, data_dir, finder=find_blender):
    """FBX bytes -> (GLB bytes, summary). Failures become structured errors."""
    with tempfile.TemporaryDirectory(dir=data_dir) as folder:
        source, target, summary = (
            Path(folder, n) for n in ("in.fbx", "out.glb", "s.json")
        )
        source.write_bytes(data)
        run(finder, "blender_fbx_in.py", [source, target, summary])
        info = {}
        if summary.is_file():
            try:
                info = json.loads(summary.read_text("utf8"))
            except ValueError:
                info = {}
        if info.get("ok") and target.is_file():
            return target.read_bytes(), info
        code = info.get("code")
        if code == "no_armature" or code == "no_bones":
            raise AppError(
                issue(
                    "FBX_NO_ARMATURE",
                    "FBX 안에서 본(Armature)을 찾지 못했습니다.",
                    "FBX 파일",
                    "스켈레톤이 포함되도록 내보내거나, 같은 리그를 GLB로 올리거나, 기본 손을 사용하세요.",
                    "standard",
                )
            )
        raise AppError(
            issue(
                "FBX_READ_FAILED",
                "Blender가 이 FBX를 읽지 못했습니다. 손상되었거나 지원하지 않는 버전일 수 있습니다.",
                "FBX 파일",
                "Blender에서 직접 열어 보고, 열리면 GLB로 내보내 올리세요. 열리지 않으면 FBX를 다시 내보내세요(바이너리 FBX 7.x 권장).",
                "standard",
            )
        )


def write_fbx(glb, data_dir, fps, preset="default", finder=find_blender, name="HandMotion"):
    """Animated GLB bytes -> FBX bytes (.blend bytes with preset "blend")."""
    with tempfile.TemporaryDirectory(dir=data_dir) as folder:
        source, target = Path(folder, "in.glb"), Path(folder, "out.blend" if preset == "blend" else "out.fbx")
        source.write_bytes(glb)
        done = run(finder, "blender_fbx.py", [source, target, fps, preset, name])
        if done.returncode or not target.is_file() or target.stat().st_size < 1000:
            raise AppError(
                issue(
                    "FBX_CONVERT_FAILED",
                    "Blender가 FBX 변환에 실패했습니다.",
                    "Blender 변환",
                    "GLB로 저장해 Blender에서 직접 FBX로 내보낼 수 있습니다. 반복되면 Blender 버전을 올리거나 리그를 단순화하세요.",
                    "glb",
                ),
                502,
            )
        return target.read_bytes()
