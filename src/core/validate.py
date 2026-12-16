"""Pre-flight checks for uploaded rigs and for output files.

``check_glb`` never raises on bad user data: every problem becomes an ``Issue``.
Blocking problems are errors, everything the app can work around is a warning.
"""

import json
import os
import re
import struct
from collections import Counter

import numpy as np

from src.core.errors import (
    CONVERT,
    EXCLUDE,
    STANDARD,
    AppError,
    issue,
)

MAX_RIG_BYTES = int(os.environ.get("HANDMOTION_MAX_RIG_MB", "128")) * 1024 * 1024
MAX_VIDEO_BYTES = int(os.environ.get("HANDMOTION_MAX_VIDEO_MB", "4096")) * 1024 * 1024
BONE_WARN = 512
BONE_LIMIT = 2048
UNSUPPORTED = {
    "KHR_draco_mesh_compression": "Draco 메시 압축",
    "EXT_meshopt_compression": "meshopt 압축",
    "KHR_texture_basisu": "KTX2(Basis) 텍스처",
    "EXT_texture_webp": "WebP 텍스처",
}
BAD_NAME = "[\x00-\x1f]"
FBX_BINARY = b"Kaydara FBX Binary  \x00"


def check_upload(name, head, size, extensions, limit):
    """Extension, size and magic-byte checks before a file is stored."""
    ext = os.path.splitext(name or "")[1].lower()
    if ext not in extensions:
        raise AppError(
            issue(
                "FILE_EXTENSION",
                f"지원하지 않는 파일 형식입니다 ({ext or '확장자 없음'}).",
                name or "업로드 파일",
                "다음 형식만 올릴 수 있습니다: " + ", ".join(extensions) + ".",
                STANDARD if ".glb" in extensions else None,
            )
        )
    if size == 0:
        raise AppError(
            issue(
                "FILE_EMPTY",
                "파일이 비어 있습니다.",
                name,
                "내보내기가 끝난 파일인지 확인하고 다시 올리세요.",
            )
        )
    if size > limit:
        raise AppError(
            issue(
                "FILE_TOO_LARGE",
                f"파일이 너무 큽니다 ({size / 2**20:.0f}MB, 상한 {limit / 2**20:.0f}MB).",
                name,
                "텍스처를 줄이거나 불필요한 메시를 지운 뒤 다시 내보내세요.",
                STANDARD if ".glb" in extensions else None,
            ),
            413,
        )
    if ext == ".glb" and head[:4] != b"glTF":
        raise AppError(
            issue(
                "FILE_MAGIC",
                "GLB 파일이 아닙니다. 확장자는 .glb지만 내용이 GLB 형식이 아닙니다.",
                name,
                "glTF Binary(.glb) 형식으로 다시 내보내세요. .gltf(텍스트)나 이름만 바꾼 파일은 안 됩니다.",
                STANDARD,
            )
        )
    if ext == ".fbx" and not (
        head.startswith(FBX_BINARY) or head.lstrip()[:1] == b";" or b"FBX" in head[:64]
    ):
        raise AppError(
            issue(
                "FILE_MAGIC",
                "FBX 파일이 아닙니다. 확장자는 .fbx지만 내용이 FBX 형식이 아닙니다.",
                name,
                "Blender 등에서 FBX로 다시 내보내거나 GLB를 사용하세요.",
                STANDARD,
            )
        )


def parse_glb(data):
    """(doc, blob). Structural damage raises AppError with the exact cause."""

    def bad(code, message, fix):
        return AppError(issue(code, message, "GLB 파일 구조", fix, STANDARD))

    if len(data) < 20:
        raise bad(
            "GLB_TRUNCATED",
            "GLB 파일이 너무 짧아 읽을 수 없습니다.",
            "다시 내보내거나 다시 내려받으세요.",
        )
    magic, version, total = struct.unpack_from("<4sII", data)
    if magic != b"glTF":
        raise bad(
            "FILE_MAGIC",
            "GLB 머리글이 올바르지 않습니다.",
            "GLB 2.0으로 다시 내보내세요.",
        )
    if version != 2:
        raise bad(
            "GLB_VERSION",
            f"GLB 버전 {version}은 지원하지 않습니다(2.0만 지원).",
            "glTF 2.0 GLB로 다시 내보내세요.",
        )
    if total != len(data):
        raise bad(
            "GLB_LENGTH_MISMATCH",
            f"GLB 머리글의 길이({total}바이트)와 실제 파일 크기({len(data)}바이트)가 다릅니다. 업로드·다운로드 중 잘렸거나 손상된 파일입니다.",
            "원본에서 GLB를 다시 내보내거나 다시 내려받으세요.",
        )
    n, kind = struct.unpack_from("<I4s", data, 12)
    if kind != b"JSON" or 20 + n > len(data):
        raise bad(
            "GLB_CHUNK_LENGTH",
            "첫 JSON 청크의 길이가 파일 크기를 넘거나 형식이 맞지 않습니다.",
            "손상된 파일입니다. GLB를 다시 내보내세요.",
        )
    try:
        doc = json.loads(data[20 : 20 + n])
        if not isinstance(doc, dict):
            raise TypeError("JSON root must be an object")
    except (ValueError, TypeError, UnicodeDecodeError):
        raise bad(
            "GLB_JSON_INVALID",
            "GLB 안의 JSON을 읽을 수 없습니다(문법 오류 또는 잘못된 인코딩).",
            "손상된 파일입니다. GLB를 다시 내보내세요.",
        ) from None
    blob = b""
    pos = 20 + n
    if pos < len(data):
        if pos + 8 > len(data):
            raise bad(
                "GLB_CHUNK_LENGTH",
                "두 번째 청크 머리글이 잘려 있습니다.",
                "GLB를 다시 내보내세요.",
            )
        size, kind = struct.unpack_from("<I4s", data, pos)
        if pos + 8 + size > len(data):
            raise bad(
                "GLB_CHUNK_LENGTH",
                f"BIN 청크 길이({size}바이트)가 파일 끝을 넘습니다.",
                "손상된 파일입니다. GLB를 다시 내보내세요.",
            )
        if kind == b"BIN\0":
            blob = data[pos + 8 : pos + 8 + size]
    for b in doc.get("buffers", []):
        if "uri" in b:
            raise AppError(
                issue(
                    "GLB_EXTERNAL_URI",
                    "GLB가 외부 파일(buffer/이미지 uri)을 참조합니다.",
                    "buffers/images",
                    "모든 자원을 파일 안에 포함(embed)해 GLB로 내보내세요.",
                    STANDARD,
                )
            )
        if b.get("byteLength", 0) > len(blob) + 3:
            raise bad(
                "GLB_CHUNK_LENGTH",
                "버퍼 길이가 BIN 청크보다 큽니다. 데이터가 잘려 있습니다.",
                "GLB를 다시 내보내세요.",
            )
    return doc, blob


def _scale(node):
    if "matrix" in node:
        try:
            m = np.array(node["matrix"], float).reshape(4, 4).T[:3, :3]
        except ValueError:
            return None
        s = np.linalg.norm(m, axis=0)
        return s, float(np.linalg.det(m))
    s = np.array(node.get("scale", [1, 1, 1]), float)
    if s.shape != (3,):
        return None
    return np.abs(s), float(np.prod(np.sign(s)))


def check_hierarchy(doc):
    """Issues in the node graph, found without building a Rig."""
    nodes = doc.get("nodes", [])
    out = []
    parents = {}
    for i, n in enumerate(nodes):
        for c in n.get("children", []):
            if not isinstance(c, int) or not 0 <= c < len(nodes):
                out.append(
                    issue(
                        "RIG_INVALID_HIERARCHY",
                        f"노드 {i}({n.get('name', i)})의 자식 번호 {c}가 존재하지 않습니다.",
                        f"nodes[{i}]",
                        "손상된 파일입니다. 리그를 다시 내보내세요.",
                        STANDARD,
                    )
                )
            elif c in parents:
                out.append(
                    issue(
                        "RIG_INVALID_HIERARCHY",
                        f"노드 {c}({nodes[c].get('name', c)})가 부모를 둘 이상 가집니다.",
                        f"nodes[{c}]",
                        "한 본에는 부모가 하나만 있어야 합니다. 리그를 다시 내보내세요.",
                        STANDARD,
                    )
                )
            else:
                parents[c] = i
    if out:
        return out
    for i in range(len(nodes)):
        seen = {i}
        j = i
        while j in parents:
            j = parents[j]
            if j in seen:
                return [
                    issue(
                        "RIG_CYCLE",
                        f"본 계층이 순환합니다 ('{nodes[j].get('name', j)}' 근처).",
                        f"nodes[{j}]",
                        "부모-자식 관계가 원을 이루지 않도록 리그를 고쳐 다시 내보내세요.",
                        STANDARD,
                    )
                ]
            seen.add(j)
    return []


def check_rig_doc(doc):
    """(errors, warnings, info) for a parsed GLB document."""
    errors, warnings = [], []
    nodes = doc.get("nodes", [])
    for ext in doc.get("extensionsRequired", []):
        if ext in UNSUPPORTED:
            errors.append(
                issue(
                    "GLB_UNSUPPORTED_EXTENSION",
                    f"{UNSUPPORTED[ext]}({ext})이 필수로 쓰인 파일은 읽을 수 없습니다.",
                    "extensionsRequired",
                    "압축 없이 내보내세요(Blender: 내보내기 > 압축 해제 / Draco 끄기).",
                    STANDARD,
                    extension=ext,
                )
            )
        elif ext not in ("KHR_materials_unlit", "KHR_texture_transform"):
            warnings.append(
                issue(
                    "GLB_UNKNOWN_EXTENSION",
                    f"알 수 없는 필수 확장({ext})이 있습니다. 미리보기가 다르게 보일 수 있습니다.",
                    "extensionsRequired",
                    "문제가 있으면 확장 없이 다시 내보내세요.",
                )
            )
    for ext in doc.get("extensionsUsed", []):
        if ext in UNSUPPORTED and ext not in doc.get("extensionsRequired", []):
            warnings.append(
                issue(
                    "GLB_UNSUPPORTED_EXTENSION_USED",
                    f"{UNSUPPORTED[ext]}({ext})이 쓰였습니다. 미리보기에서 일부 메시가 보이지 않을 수 있습니다.",
                    "extensionsUsed",
                    "필요하면 압축 없이 다시 내보내세요.",
                    extension=ext,
                )
            )
    if not nodes:
        errors.append(
            issue(
                "RIG_NO_JOINTS",
                "리그에 본(노드)이 하나도 없습니다.",
                "nodes",
                "스켈레톤(Armature)이 포함되도록 내보내거나 기본 손을 사용하세요.",
                STANDARD,
            )
        )
        return errors, warnings, {"nodes": 0}
    errors += check_hierarchy(doc)
    if errors:
        return errors, warnings, {"nodes": len(nodes)}

    skins = doc.get("skins", [])
    joints = []
    if not skins:
        warnings.append(
            issue(
                "RIG_NO_SKIN",
                "스킨(메시와 본의 연결)이 없습니다. 3D 미리보기에는 본 선만 표시됩니다.",
                "skins",
                "메시까지 보려면 스킨이 있는 리그를 올리세요. 출력은 그대로 가능합니다.",
            )
        )
    else:
        if len(skins) > 1:
            warnings.append(
                issue(
                    "RIG_MULTI_SKIN",
                    f"스킨이 {len(skins)}개 있습니다. 본 계층 전체를 기준으로 사용하고 스킨은 건드리지 않습니다.",
                    "skins",
                    "본 매핑이 이상하면 한 스킨만 남기고 다시 내보내세요.",
                )
            )
        for si, skin in enumerate(skins):
            js = skin.get("joints", [])
            if not js:
                errors.append(
                    issue(
                        "RIG_NO_JOINTS",
                        f"스킨 {si}에 조인트(본)가 0개입니다.",
                        f"skins[{si}].joints",
                        "본이 연결된 리그를 내보내거나 기본 손을 사용하세요.",
                        STANDARD,
                    )
                )
            for j in js:
                if not isinstance(j, int) or not 0 <= j < len(nodes):
                    errors.append(
                        issue(
                            "RIG_JOINT_MISSING",
                            f"스킨 {si}의 조인트 번호 {j}에 해당하는 노드가 없습니다.",
                            f"skins[{si}].joints",
                            "손상된 파일입니다. 리그를 다시 내보내세요.",
                            STANDARD,
                        )
                    )
                else:
                    joints.append(j)
    count = len(set(joints)) or len(nodes)
    if count > BONE_LIMIT:
        errors.append(
            issue(
                "RIG_TOO_MANY_BONES",
                f"본이 너무 많습니다({count}개, 상한 {BONE_LIMIT}개).",
                "nodes",
                "손 리그만 남기거나 불필요한 본을 지워 다시 내보내세요.",
                STANDARD,
                count=count,
            )
        )
    elif count > BONE_WARN:
        warnings.append(
            issue(
                "RIG_MANY_BONES",
                f"본이 많습니다({count}개). 미리보기와 출력이 느려질 수 있습니다.",
                "nodes",
                "손 리그만 남기면 더 빠릅니다.",
                count=count,
            )
        )
    if doc.get("animations"):
        warnings.append(
            issue(
                "RIG_HAS_ANIMATION",
                f"이 리그에는 이미 애니메이션이 {len(doc['animations'])}개 있습니다. 새 애니메이션은 마지막에 추가되고 기존 것은 그대로 유지됩니다.",
                "animations",
                "기존 동작에 손가락만 얹으려면 '기존 애니메이션과 합성'을 사용하세요.",
            )
        )
    names = Counter(n.get("name", "") for n in nodes)
    dup = {k: v for k, v in names.items() if v > 1 and k}
    if dup:
        seen = set()
        extra = []
        for i, n in enumerate(nodes):
            k = n.get("name", "")
            if k in dup and k in seen:
                extra.append(i)
            seen.add(k)
        warnings.append(
            issue(
                "RIG_DUPLICATE_NAMES",
                f"이름이 같은 본이 있습니다: {', '.join(list(dup)[:4])}{' 등' if len(dup) > 4 else ''}. 매핑이 모호할 수 있습니다.",
                "nodes",
                "뒤쪽 중복 본을 제외하거나 이름을 고쳐 다시 내보내세요.",
                EXCLUDE,
                duplicates=list(dup),
                exclude=extra,
            )
        )
    odd, mirrored = [], []
    for i, n in enumerate(nodes):
        found = _scale(n)
        if found is None:
            continue
        s, det = found
        if det < 0:
            mirrored.append(i)
        elif s.size and (s.max() - s.min()) > 1e-3 * max(s.max(), 1e-9):
            odd.append(i)
    if mirrored:
        warnings.append(
            issue(
                "RIG_NEGATIVE_SCALE",
                f"음수(미러) 스케일 노드가 {len(mirrored)}개 있습니다 (예: {nodes[mirrored[0]].get('name', mirrored[0])}). 손 본이 이에 속하면 회전을 계산할 수 없습니다.",
                f"nodes[{mirrored[0]}]",
                "Blender에서 스케일 적용(Ctrl+A > Scale) 후 다시 내보내세요.",
                CONVERT,
                nodes=mirrored[:20],
            )
        )
    if odd:
        warnings.append(
            issue(
                "RIG_NONUNIFORM_SCALE",
                f"비균일 스케일 노드가 {len(odd)}개 있습니다 (예: {nodes[odd[0]].get('name', odd[0])}). 손 본이 이에 속하면 회전이 뒤틀립니다.",
                f"nodes[{odd[0]}]",
                "Blender에서 스케일 적용(Ctrl+A > Scale) 후 다시 내보내세요.",
                CONVERT,
                nodes=odd[:20],
            )
        )
    info = {
        "nodes": len(nodes),
        "joints": len(set(joints)),
        "skins": len(skins),
        "animations": len(doc.get("animations", [])),
    }
    return errors, warnings, info


def check_glb(data):
    """Full report for a GLB: parse, then rig-level checks."""
    doc, blob = parse_glb(data)
    errors, warnings, info = check_rig_doc(doc)
    return (
        doc,
        blob,
        {
            "ok": not errors,
            "errors": [e.dump() for e in errors],
            "warnings": [w.dump() for w in warnings],
            "info": info,
        },
        errors,
    )


def require_valid(data):
    """Parse and validate, raising the first error (all listed in ``issues``)."""
    doc, blob, report, errors = check_glb(data)
    if errors:
        raise AppError(errors[0], 422, errors)
    return doc, blob, report


def safe_name(name):
    return re.sub(BAD_NAME, "", name or "")


def verify_output(data, expect):
    """Re-read a written GLB and check what was promised.

    ``expect`` = {nodes, duration, fps, roles(count of animated channels min), names}.
    Returns a list of problems (empty when good) and a report of what was checked.
    """
    problems = []
    try:
        doc, blob = parse_glb(data)
    except AppError as e:
        return [e.issue.message], {}
    nodes = doc.get("nodes", [])
    if len(nodes) != expect["nodes"]:
        problems.append(f"본 수가 달라졌습니다 ({expect['nodes']} → {len(nodes)}).")
    anims = doc.get("animations", [])
    if not anims:
        return problems + ["애니메이션이 기록되지 않았습니다."], {}
    anim = anims[-1]
    channels = anim.get("channels", [])
    if len(channels) < expect.get("channels", 1):
        problems.append(
            f"애니메이션 채널이 부족합니다 ({len(channels)} < {expect['channels']})."
        )
    checked = {"channels": len(channels), "keyframes": 0, "duration": 0.0}
    for ch in channels:
        s = anim["samplers"][ch["sampler"]]
        t = _read(doc, blob, s["input"])
        v = _read(doc, blob, s["output"])
        path = ch["target"]["path"]
        name = nodes[ch["target"]["node"]].get("name", ch["target"]["node"])
        if not np.isfinite(t).all() or not np.isfinite(v).all():
            problems.append(f"'{name}' {path} 값에 NaN/무한대가 있습니다.")
            continue
        if np.any(np.diff(t[:, 0]) <= 0):
            problems.append(f"'{name}' {path} 키프레임 시각이 증가하지 않습니다.")
        if len(t) != len(v):
            problems.append(f"'{name}' {path} 시각 수와 값 수가 다릅니다.")
        if path == "rotation":
            norm = np.linalg.norm(v, axis=1)
            if np.abs(norm - 1).max() > 1e-3:
                problems.append(f"'{name}' 회전 쿼터니언이 정규화되지 않았습니다.")
        checked["keyframes"] = max(checked["keyframes"], len(t))
        checked["duration"] = max(checked["duration"], float(t[-1, 0]))
    want = expect.get("duration")
    if want is not None and abs(checked["duration"] - want) > 1.5 / max(
        expect.get("fps", 30), 1
    ):
        problems.append(
            f"애니메이션 길이가 맞지 않습니다 (기대 {want:.3f}초, 실제 {checked['duration']:.3f}초)."
        )
    return problems, checked


def _read(doc, blob, index):
    acc = doc["accessors"][index]
    width = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[acc["type"]]
    view = doc["bufferViews"][acc["bufferView"]]
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    return np.frombuffer(
        blob, dtype="<f4", count=acc["count"] * width, offset=start
    ).reshape(acc["count"], width)
