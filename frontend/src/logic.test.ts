import { describe, expect, it } from "vitest";
import type { RawFrame, Hand } from "./api";
import {
  followSingleHand,
  parseWristOffsets,
  parseHandCorrections,
  parseFingerCurls,
  migrateLegacyCorrections,
  clampShift,
  missingOptionalFeatures,
  parseFingerLimits,
  fingerPreviewTurns,
  fingerTotals,
  fingerPreviewExtra,
  projectSettings,
  projectSummary,
  reachCovered,
  makeGate,
  effectiveCurl,
  mergeHandCorrections,
  unsupportedCorrectionFields,
  ignoredCorrectionFields,
  detectedSides,
  analyzeGaps,
  setRangeEdge,
  commitRangeText,
  applyExclusions,
  clipDuration,
  compositeFits,
  armLabel,
  structureText,
  handOf,
  diagnoseRig,
  explainVideoError,
  frameAt,
  fpsText,
  relevantErrors,
  sampleCount,
  trackStats,
  frameStatus,
  poseNotice,
  droppedByHand,
  followBoth,
  bothView,
  unionView,
  suggestHands,
} from "./logic";

const hand: Hand = { side: "Right", score: 1, image: [], world: [] };
function frames(pattern: string, fps = 60, offset = 0): RawFrame[] {
  return [...pattern].map((c, i) => ({
    frame: offset + i,
    time: (offset + i) / fps,
    duration: 1 / fps,
    hands: c === "x" ? [] : [hand],
  }));
}

describe("T01 표본 수", () => {
  const times = Array.from({ length: 600 }, (_, i) => i / 60);
  const video = { times, duration: 10 };
  it("120~239 는 2초이며 24/30/60fps 에서 48/60/120개", () => {
    const d = clipDuration(video, 120, 239);
    expect(d).toBeCloseTo(2, 9);
    expect([24, 30, 60].map((f) => sampleCount(d, f))).toEqual([48, 60, 120]);
  });
  it("0~599 는 10초, 240/300/600개", () => {
    const d = clipDuration(video, 0, 599);
    expect([24, 30, 60].map((f) => sampleCount(d, f))).toEqual([240, 300, 600]);
  });
  it("한 프레임 선택도 표본 1개 이상", () => {
    expect(sampleCount(clipDuration(video, 5, 5), 24)).toBe(1);
  });
});

describe("T02 가변 프레임률", () => {
  it("표시 시각 기준으로 프레임을 찾는다", () => {
    const times = [0, 0.01, 0.05, 0.2];
    expect(frameAt(times, 0)).toBe(0);
    expect(frameAt(times, 0.04)).toBe(1);
    expect(frameAt(times, 0.05)).toBe(2);
    expect(frameAt(times, 9)).toBe(3);
    expect(clipDuration({ times, duration: 0.3 }, 1, 2)).toBeCloseTo(0.19, 9);
  });
  it("원본 FPS 표기", () => {
    expect(fpsText({ fps: 60, vfr: false })).toBe("60fps");
    expect(fpsText({ fps: 29.97, vfr: true })).toContain("가변");
  });
});

describe("T06 누락 분류", () => {
  it("3프레임(50ms)은 보간 대상, 12프레임(200ms)은 80ms 초과", () => {
    const g = analyzeGaps(frames("oooxxxooooxxxxxxxxxxxxoo"), "Right");
    expect(g.map((x) => x.kind)).toEqual(["interp", "long"]);
    expect(Math.round(g[0].ms)).toBe(50);
    expect(Math.round(g[1].ms)).toBe(200);
  });
  it("사용자가 늘린 한도 안의 누락은 보간 대상이며 신뢰 낮음으로 표시", () => {
    const f = frames("oooxxxooooxxxxxxxxxxxxoo");
    const g = analyzeGaps(f, "Right", [], 300);
    expect(g.map((x) => x.kind)).toEqual(["interp", "interp"]);
    expect(g.map((x) => !!x.extended)).toEqual([false, true]);
    expect(trackStats(f, "Right", [], 300).unresolved).toBe(false);
    expect(analyzeGaps(f, "Right", [], 150)[1].kind).toBe("long");
    expect(analyzeGaps(f, "Right", [], 10)[1].kind).toBe("long"); // 80ms 아래로는 내려가지 않음
  });
  it("경계 누락은 한도를 늘려도 보간 대상이 아님", () => {
    expect(analyzeGaps(frames("xxooxx"), "Right", [], 1000).map((x) => x.kind)).toEqual(["edge", "edge"]);
  });
  it("경계 누락은 보간 대상이 아님", () => {
    const g = analyzeGaps(frames("xxooxx"), "Right");
    expect(g.map((x) => x.kind)).toEqual(["edge", "edge"]);
  });
  it("통계", () => {
    const s = trackStats(frames("oxxxoxxxxxxxxxxo"), "Right");
    expect(s.interp).toBe(1);
    expect(s.long).toBe(1);
    expect(s.unresolved).toBe(true);
    expect(s.firstMissing).toBe(false);
    expect(s.detectedRatio).toBeCloseTo(3 / 16, 5);
  });
  it("다른 손은 검출로 세지 않음", () => {
    const f = frames("ooo");
    f[1].hands = [{ ...hand, side: "Left" }];
    expect(analyzeGaps(f, "Right")[0].kind).toBe("interp");
  });
});

describe("오류 문구", () => {
  it("디코딩 실패에서 코덱과 위치를 추출", () => {
    const e = explainVideoError("hevc frame 12: Invalid timestamps. Try H.264 MP4.");
    expect(e.codec).toBe("hevc");
    expect(e.position).toContain("12");
    expect(e.guide).toContain("H.264");
  });
  it("매핑 오류는 해당 행에만, 제외한 행은 무시", () => {
    const errs = { wrist: "x", index1: "Duplicate target", ring2: "Missing or invalid bone", pinky3: "Missing or invalid bone" };
    const r = relevantErrors(errs, { index1: 3, wrist: 1 }, ["index1"], ["pinky3"]);
    expect(Object.keys(r).sort()).toEqual(["index1", "wrist"]);
  });
  it("본 없는 모델 진단", () => {
    expect(diagnoseRig({ nodes: [], mapping: {} })).toBe("no-bones");
    expect(
      diagnoseRig({ nodes: [{ id: 0, name: "a", parent: null, path: "a" }, { id: 1, name: "b", parent: 0, path: "a/b" }], mapping: {} }),
    ).toBe("no-candidates");
  });
  it("제외 적용", () => {
    expect(applyExclusions({ a: 1, b: 2 }, ["a"])).toEqual({ b: 2 });
  });
});

describe("좌우 교환 · 합성", () => {
  it("교환 구간 안에서만 반대 손 라벨을 읽는다", () => {
    const f = frames("ooo");
    f[1].hands = [{ ...hand, side: "Left" }];
    expect(handOf(f[1], "Right")).toBeUndefined();
    expect(handOf(f[1], "Right", [[1, 1]])).toBeDefined();
    expect(handOf(f[0], "Right", [[1, 1]])).toBeDefined();
    expect(handOf(f[2], "Right", [[1, 1]])).toBeDefined();
    expect(analyzeGaps(f, "Right", [[1, 1]])).toEqual([]);
    expect(analyzeGaps(f, "Right").length).toBe(1);
  });
  it("삽입 구간이 기존 애니메이션 안에 있어야 한다", () => {
    expect(compositeFits(1, 2, 4)).toBe(true);
    expect(compositeFits(2.5, 2, 4)).toBe(false);
    expect(compositeFits(-1, 1, 4)).toBe(false);
  });
});

describe("setRangeEdge", () => {
  const last = 299;
  const def = { start: 0, end: 119 };
  it("시작→끝 순서: 120~239 (120표본)", () => {
    const a = setRangeEdge("start", 120, def, last);
    const b = setRangeEdge("end", 239, a, last);
    expect(b).toEqual({ start: 120, end: 239 });
    expect(b.end - b.start + 1).toBe(120);
  });
  it("끝→시작 순서: 120~239 (120표본)", () => {
    const a = setRangeEdge("end", 239, def, last);
    expect(setRangeEdge("start", 120, a, last)).toEqual({ start: 120, end: 239 });
  });
  it("단일 프레임 선택 유지", () => {
    expect(setRangeEdge("start", 50, { start: 0, end: 50 }, last)).toEqual({ start: 50, end: 50 });
    expect(setRangeEdge("end", 7, { start: 7, end: 100 }, last)).toEqual({ start: 7, end: 7 });
  });
  it("영상 경계 0과 마지막 프레임으로 제한", () => {
    expect(setRangeEdge("start", -5, def, last).start).toBe(0);
    expect(setRangeEdge("end", 9999, def, last).end).toBe(last);
    expect(setRangeEdge("start", 9999, def, last)).toEqual({ start: last, end: last });
    expect(setRangeEdge("end", -1, def, last)).toEqual({ start: 0, end: 0 });
  });
});

describe("commitRangeText (타이핑 중 임시 문자열 → 확정)", () => {
  const last = 299;
  it("한 자리씩 타이핑해도 중간값은 확정되지 않고 최종 120~239", () => {
    let r = { start: 0, end: last };
    r = commitRangeText("start", "120", r, last);
    // 끝 필드는 "2","23","239"가 draft일 뿐 — 확정은 마지막 한 번
    expect(r).toEqual({ start: 120, end: last });
    r = commitRangeText("end", "239", r, last);
    expect(r).toEqual({ start: 120, end: 239 });
    expect(r.end - r.start + 1).toBe(120);
  });
  it("끝→시작 순서", () => {
    let r = commitRangeText("end", "239", { start: 0, end: last }, last);
    r = commitRangeText("start", "120", r, last);
    expect(r).toEqual({ start: 120, end: 239 });
  });
  it("빈/비숫자 입력은 이전 값 유지", () => {
    const r = { start: 120, end: 239 };
    expect(commitRangeText("end", "", r, last)).toBe(r);
    expect(commitRangeText("start", "  ", r, last)).toBe(r);
    expect(commitRangeText("start", "abc", r, last)).toBe(r);
  });
  it("단일 프레임과 영상 경계", () => {
    expect(commitRangeText("end", "120", { start: 120, end: 239 }, last)).toEqual({ start: 120, end: 120 });
    expect(commitRangeText("start", "0", { start: 5, end: 9 }, last)).toEqual({ start: 0, end: 9 });
    expect(commitRangeText("end", "299", { start: 5, end: 9 }, last)).toEqual({ start: 5, end: 299 });
    expect(commitRangeText("end", "999", { start: 5, end: 9 }, last).end).toBe(last);
    expect(commitRangeText("start", "299", { start: 5, end: 9 }, last)).toEqual({ start: 299, end: 299 });
  });
});

describe("followSingleHand", () => {
  const hand = (side: "Left" | "Right", score: number, x = 0.5) => ({ side, score, image: [[x, 0.5, 0]], world: [] });
  const f = (frame: number, hands: ReturnType<typeof hand>[]) => ({ frame, time: frame / 60, duration: 1 / 60, hands });
  it("라벨이 뒤집힌 프레임도 위치가 이어지면 같은 손으로 읽는다", () => {
    const out = followSingleHand([f(0, [hand("Right", 0.9)]), f(1, [hand("Left", 0.8)]), f(2, [])], "Right");
    expect(out.map((r) => handOf(r, "Right")?.score)).toEqual([0.9, 0.8, undefined]);
  });
  it("선택한 쪽 라벨이 있으면 그대로 둔다", () => {
    const row = f(0, [hand("Left", 0.99), hand("Right", 0.6)]);
    expect(handOf(followSingleHand([row], "Right")[0], "Right")?.score).toBe(0.6);
  });
  it("이어지지 않는 위치의 손은 같은 손으로 보지 않는다", () => {
    const out = followSingleHand([f(0, [hand("Right", 0.9, 0.2)]), f(1, [hand("Left", 0.8, 0.9)])], "Right");
    expect(handOf(out[1], "Right")).toBeUndefined();
  });
  it("오래된 기준 손목(6프레임 초과)과 멀어도 영상에 보이는 손은 쓴다", () => {
    const rows = [f(0, [hand("Right", 0.9, 0.1)]), ...Array.from({ length: 10 }, (_, i) => f(i + 1, [hand("Left", 0.8, 0.9)]))];
    const out = followSingleHand(rows, "Right");
    expect(handOf(out[1], "Right")).toBeUndefined(); // 직전 프레임과 갑자기 멀어짐
    expect(out.slice(8).every((r) => handOf(r, "Right"))).toBe(true); // 기준이 오래되면 가장 가까운 손
  });
  it("앞쪽 프레임이 뒤쪽 기준과 멀어도 기준이 멀리 있으면 쓴다", () => {
    const rows = [...Array.from({ length: 10 }, (_, i) => f(i, [hand("Left", 0.8, 0.9)])), f(10, [hand("Right", 0.9, 0.1)])];
    expect(handOf(followSingleHand(rows, "Right")[0], "Right")).toBeDefined();
  });
  it("수동 교환 구간은 따라가지 않는다", () => {
    const out = followSingleHand([f(0, [hand("Right", 0.9)]), f(1, [hand("Right", 0.9)])], "Right", [[1, 1]]);
    expect(handOf(out[1], "Right", [[1, 1]])).toBeUndefined();
  });
});

describe("detectedSides", () => {
  const hand = (side: "Left" | "Right") => ({ side, score: 1, image: [], world: [] });
  const f = (frame: number, hands: ReturnType<typeof hand>[]) => ({ frame, time: frame / 60, duration: 1 / 60, hands });
  it("선택한 쪽이 전혀 없고 반대쪽만 있으면 반대쪽을 제안한다", () => {
    expect(detectedSides([f(0, [hand("Left")]), f(1, [])], "Right").suggest).toBe("Left");
    expect(detectedSides([f(0, [hand("Left")]), f(1, [hand("Right")])], "Right").suggest).toBeNull();
    expect(detectedSides([f(0, [])], "Right").suggest).toBeNull();
  });
});

describe("arm structure text", () => {
  it("states that the hand branch is separate from the arm chain", () => {
    expect(structureText({ hand_under_arm: false, shared_parent_name: "_rootJoint" }, true)).toContain("_rootJoint 아래 별도 가지");
    expect(structureText({ hand_under_arm: true, shared_parent_name: null }, true)).toContain("자손");
    expect(structureText({ hand_under_arm: false, shared_parent_name: null }, false)).toContain("찾지 못했습니다");
    expect(armLabel("upperarm")).toBe("상완");
  });
});

import { ApiError, asIssue, issueText } from "./api";
import { armFrameAt, describeError, fallbackActions, reportLines, rolesOnNodes } from "./logic";

describe("오류 대비", () => {
  const issue = { code: "GLB_TRUNCATED", message: "GLB 파일이 잘렸습니다.", where: "GLB 파일 구조", fix: "다시 내보내세요.", fallback: "standard" };
  it("구조화된 오류는 무엇·어디·해결 순으로 보인다", () => {
    expect(asIssue(issue)?.code).toBe("GLB_TRUNCATED");
    expect(issueText(issue)).toBe("GLB 파일이 잘렸습니다. · 위치: GLB 파일 구조 · 해결: 다시 내보내세요.");
    const e = new ApiError(422, issue);
    expect(e.issue?.code).toBe("GLB_TRUNCATED");
    expect(describeError(e)).toContain("해결:");
  });
  it("옛 형식(문자열·역할별 객체)도 그대로 처리한다", () => {
    expect(new ApiError(422, "Invalid inclusive range").message).toBe("Invalid inclusive range");
    expect(new ApiError(422, { index1: "Duplicate target" }).message).toBe("index1: Duplicate target");
    expect(asIssue({ index1: "x" })).toBeNull();
  });
  it("알 수 없는 값도 한국어 안내로 바꾼다", () => {
    expect(describeError(undefined)).toContain("알 수 없는 오류");
    expect(describeError("x")).toContain("알 수 없는 오류");
  });
  it("대체 경로는 버튼으로 줄 수 있는 것만 낸다", () => {
    expect(fallbackActions({ fallback: "standard" })).toEqual(["standard", "numeric"]);
    expect(fallbackActions({ fallback: "numeric" })).toEqual(["numeric", "standard"]);
    expect(fallbackActions({ fallback: "exclude" })).toEqual(["exclude"]);
    expect(fallbackActions({ fallback: "convert" })).toEqual([]);
    expect(fallbackActions({})).toEqual([]);
  });
  it("중복 본 제외 대상 역할을 찾는다", () => {
    expect(rolesOnNodes({ wrist: 3, index1: 7, index2: 8 }, [7, 9])).toEqual(["index1"]);
  });
});

describe("팔 자세·출력 보고", () => {
  const arm = {
    nodes: [{ node: 3, role: "upperarm" }],
    translation_node: null,
    frames: [{ q: [[0, 0, 0, 1]], t: null }, null, null],
    limited: 0,
    estimated: true,
    alignment: { hand_under_arm: false, aligned: true, branch_root_name: null, tip_to_wrist_gap: 0 },
  };
  it("누락 프레임은 직전 팔 자세를 쓴다", () => {
    expect(armFrameAt(arm, 2)).toBe(arm.frames[0]);
    expect(armFrameAt(arm, 0)).toBe(arm.frames[0]);
    expect(armFrameAt(undefined, 0)).toBeNull();
  });
  it("자동 처리 내용을 문장으로 요약한다", () => {
    const lines = reportLines({
      ok: true,
      gaps: { frames: 120, missing: 12, ranges: [[10, 21]], mode: "hold", auto: true, interpolated: 3 },
      warnings: [],
      checked: { channels: 20, keyframes: 121, duration: 2 },
      arm: { limited_frames: 4, max_reach_error: 0.1, estimated: true },
    });
    expect(lines[0]).toContain("12프레임");
    expect(lines[0]).toContain("10~21");
    expect(lines[0]).toContain("자동 처리");
    expect(lines.some((l) => l.includes("추정"))).toBe(true);
    expect(lines.some((l) => l.includes("4개 프레임"))).toBe(true);
    expect(reportLines(null)).toEqual([]);
  });
});

describe("경계 누락 · 검출 좌표 사용", () => {
  it("맨 앞/뒤 누락은 edge(유지), 검출이 전혀 없으면 none", () => {
    const g = analyzeGaps(frames("xxooxx"), "Right");
    expect(g.map((x) => x.kind)).toEqual(["edge", "edge"]);
    expect(gapKinds(frames("xxxx"))).toEqual(["none"]);
  });
  it("긴 누락도 앞뒤 검출이 있고 기본 2000ms 안이면 보간", () => {
    const f = frames("o" + "x".repeat(60) + "o");
    expect(analyzeGaps(f, "Right", [], 2000)[0]).toMatchObject({ kind: "interp", extended: true });
    expect(analyzeGaps(f, "Right", [], 500)[0].kind).toBe("long");
  });
  it("프레임 상태와 비율 요약", () => {
    const f = frames("xxoooxxoxxxxxxxxxxxxxxxxxxxxxxxxo" + "xx");
    const st = frameStatus(f, "Right", [], 2000);
    expect(Array.from(st.slice(0, 3))).toEqual([3, 3, 0]);
    expect(st[5]).toBe(1);
    expect(st[9]).toBe(2);
    expect(st[st.length - 1]).toBe(3);
    const t = trackStats(f, "Right", [], 2000);
    expect(t.detectedFrames + t.interpFrames + t.heldFrames + t.noneFrames).toBe(f.length);
    expect(t.noneFrames).toBe(0);
    expect(t.unresolved).toBe(false);
  });
  it("3D 문구는 상태별로 다르다", () => {
    expect(poseNotice(0)).toBeNull();
    expect(poseNotice(3)?.text).toContain("경계 누락");
    expect(poseNotice(1)?.text).toContain("보간");
    expect(poseNotice(5)?.level).toBe("bad");
  });
  it("손이 보이는데 쓰지 않은 프레임을 센다", () => {
    const f = frames("ooo");
    f[1].hands = [{ ...hand, side: "Left" }];
    expect(droppedByHand(f, "Right").count).toBe(1);
  });
});
function gapKinds(f: RawFrame[]) {
  return analyzeGaps(f, "Right").map((x) => x.kind);
}

describe("손 모드 · 양손 따라가기", () => {
  const h = (side: "Left" | "Right", x: number, score = 0.9) => ({ side, score, image: [[x, 0.5, 0]], world: [] });
  const f = (frame: number, hands: ReturnType<typeof h>[]) => ({ frame, time: frame / 60, duration: 1 / 60, hands });
  it("두 손이 교차하고 라벨이 뒤집혀도 오른손·왼손 자리를 유지한다", () => {
    const rows = Array.from({ length: 60 }, (_, i) => {
      const a = h("Right", 0.7 - i * 0.008);
      const b = h("Left", 0.3 + i * 0.008);
      if (i >= 20 && i < 40) {
        a.side = "Left";
        b.side = "Right";
      }
      return f(i, [a, b]);
    });
    const out = followBoth(rows);
    rows.forEach((_, i) => {
      expect(out.Right[i]!.image[0][0]).toBeCloseTo(0.7 - i * 0.008, 6);
      expect(out.Left[i]!.image[0][0]).toBeCloseTo(0.3 + i * 0.008, 6);
    });
  });
  it("한 손의 라벨이 깜박여도 그 손은 같은 쪽에 남는다", () => {
    const rows = [...Array.from({ length: 10 }, (_, i) => f(i, [h("Right", 0.7)])), ...Array.from({ length: 10 }, (_, i) => f(10 + i, [h("Left", 0.7)]))];
    const out = followBoth(rows);
    expect(out.Right.every(Boolean)).toBe(true);
    expect(out.Left.every((x) => x === null)).toBe(true);
  });
  it("양손 보기와 합친 보기", () => {
    const rows = [f(0, [h("Right", 0.7), h("Left", 0.3)]), f(1, [h("Left", 0.3)]), f(2, [])];
    expect(bothView(rows)[0].hands.map((x) => x.side)).toEqual(["Right", "Left"]);
    expect(unionView(bothView(rows)).map((r) => r.hands.length)).toEqual([1, 1, 0]);
  });
  it("손 모드 제안: 두 손이 함께 보이면 양손, 한 손이면 라벨이 많은 쪽", () => {
    const two = Array.from({ length: 20 }, (_, i) => f(i, [h("Right", 0.7), h("Left", 0.3)]));
    expect(suggestHands(two).mode).toBe("Both");
    const one = Array.from({ length: 20 }, (_, i) => f(i, [h(i < 3 ? "Right" : "Left", 0.5)]));
    expect(suggestHands(one).mode).toBe("Left");
    const right = [f(0, [h("Right", 0.5)]), f(1, [h("Right", 0.5)])];
    expect(suggestHands(right).mode).toBe("Right");
  });
});

describe("parseWristOffsets", () => {
  it("영상별 보정을 읽는다", () => {
    expect(parseWristOffsets('{"a":[0,0.1,0,0.99],"b":[0.5,0,0,0.8]}')).toEqual({ a: [0, 0.1, 0, 0.99], b: [0.5, 0, 0, 0.8] });
  });
  it("깨진 값은 버리고 나머지는 살린다", () => {
    expect(parseWristOffsets('{"ok":[0,0,0,1],"len":[0,0,1],"str":["a",0,0,1],"zero":[0,0,0,0],"nul":null}')).toEqual({ ok: [0, 0, 0, 1] });
  });
  it("저장값이 없거나 JSON이 아니거나 배열이면 빈 객체", () => {
    for (const raw of [null, "", "not json", "[1,2,3,4]", "5", "null"]) expect(parseWristOffsets(raw)).toEqual({});
  });
});

describe("parseHandCorrections", () => {
  it("영상별 손목 회전·위치·손가락 구부림을 읽는다", () => {
    expect(parseHandCorrections('{"a":{"rot":[0,0.1,0,0.99],"shift":[0.01,0,0],"curl":20}}')).toEqual({
      a: { rot: [0, 0.1, 0, 0.99], shift: [0.01, 0, 0], curl: 20 },
    });
  });
  it("일부만 있어도 되고, 아무 보정도 없는 항목은 버린다", () => {
    expect(parseHandCorrections('{"a":{"curl":-15},"b":{"rot":null,"shift":null,"curl":0},"c":{}}')).toEqual({
      a: { rot: null, shift: null, curl: -15 },
    });
  });
  it("깨진 값은 버리고 구부림은 ±90도로 제한한다", () => {
    expect(parseHandCorrections('{"a":{"rot":[1,2,3],"shift":["x",0,0],"curl":500},"b":5,"c":null}')).toEqual({
      a: { rot: null, shift: null, curl: 90 },
    });
  });
  it("저장값이 없거나 JSON이 아니면 빈 객체", () => {
    for (const raw of [null, "", "not json", "[1]", "5"]) expect(parseHandCorrections(raw)).toEqual({});
  });
});

describe("mergeHandCorrections", () => {
  const stored = { rot: [0.1, 0, 0, 0.995] as [number, number, number, number], shift: [0, 0.02, 0] as [number, number, number], curl: 20 };
  it("fills in remembered values only for a project that predates the fields", () => {
    for (const saved of [undefined, {}]) {
      expect(mergeHandCorrections(saved, stored)).toEqual({ wristOffset: stored.rot, wristShift: stored.shift, fingerCurl: 20, fingerCurls: {} });
    }
  });
  it("keeps a project's explicit 'no correction' instead of another project's values", () => {
    const none = { wristOffset: null, wristShift: null, fingerCurl: 0, fingerCurls: {} };
    expect(mergeHandCorrections(none, { ...stored, curls: { index: 10 } })).toEqual(none);
  });
  it("prefers the project's own values per field", () => {
    expect(mergeHandCorrections({ wristOffset: [0, 0.2, 0, 0.98], fingerCurl: -10 }, stored)).toEqual({ wristOffset: [0, 0.2, 0, 0.98], wristShift: stored.shift, fingerCurl: -10, fingerCurls: {} });
  });
  it("is empty when neither has anything, and ignores damaged values", () => {
    expect(mergeHandCorrections(undefined, undefined)).toEqual({ wristOffset: null, wristShift: null, fingerCurl: 0, fingerCurls: {} });
    expect(mergeHandCorrections({ wristOffset: [1, 2], wristShift: "x", fingerCurl: "a", fingerCurls: [1] }, null)).toEqual({ wristOffset: null, wristShift: null, fingerCurl: 0, fingerCurls: {} });
  });
});

describe("server support for hand corrections", () => {
  it("finds correction fields missing from the server's Clip schema", () => {
    const schema = (fields: string[]) => ({ components: { schemas: { Clip: { properties: Object.fromEntries(fields.map((f) => [f, {}])) } } } });
    expect(unsupportedCorrectionFields(schema(["video", "wrist_offset", "wrist_shift", "finger_curl", "finger_curls", "finger_ranges", "linked_fingers", "finger_lock", "finger_free"]))).toEqual([]);
    expect(unsupportedCorrectionFields(schema(["video", "wrist_offset"]))).toEqual(["wrist_shift", "finger_curl", "finger_curls", "finger_ranges", "linked_fingers", "finger_lock", "finger_free"]);
    expect(unsupportedCorrectionFields(schema(["video"]))).toEqual(["wrist_offset", "wrist_shift", "finger_curl", "finger_curls", "finger_ranges", "linked_fingers", "finger_lock", "finger_free"]);
    expect(unsupportedCorrectionFields(null)).toEqual([]);
    expect(unsupportedCorrectionFields({ components: {} })).toEqual([]);
  });
  it("notices a reply that dropped corrections that were sent", () => {
    const sent = { wrist_offset: [0.1, 0, 0, 0.99], finger_curl: 10 };
    expect(ignoredCorrectionFields(sent, { video: "v" })).toEqual(["wrist_offset", "finger_curl"]);
    expect(ignoredCorrectionFields(sent, { wrist_offset: [0.1, 0, 0, 0.99], wrist_shift: null, finger_curl: 10 })).toEqual([]);
    expect(ignoredCorrectionFields({}, { video: "v" })).toEqual([]);
    expect(ignoredCorrectionFields(sent, undefined)).toEqual(["wrist_offset", "finger_curl"]);
  });
});

describe("per-finger curls", () => {
  it("reads known fingers only, clamps to ±90 and drops zeros and junk", () => {
    expect(parseFingerCurls({ index: 30, pinky: -200, thumb: 0, toe: 10, ring: "x", middle: NaN })).toEqual({ index: 30, pinky: -90 });
    for (const v of [null, undefined, 5, "a", [1, 2]]) expect(parseFingerCurls(v)).toEqual({});
  });
  it("stores per-finger values next to the old single value, which stays the 'all fingers' value", () => {
    expect(parseHandCorrections('{"a":{"curl":15,"curls":{"index":40}}}')).toEqual({ a: { rot: null, shift: null, curl: 15, curls: { index: 40 } } });
    // an old entry (only curl) keeps working and gets no per-finger values
    expect(parseHandCorrections('{"a":{"curl":15}}')).toEqual({ a: { rot: null, shift: null, curl: 15 } });
    expect(parseHandCorrections('{"a":{"curls":{"ring":-20}}}')).toEqual({ a: { rot: null, shift: null, curl: 0, curls: { ring: -20 } } });
    expect(parseHandCorrections('{"a":{"curls":{"ring":0,"x":3}}}')).toEqual({});
  });
  it("adds the all-fingers value to each finger's own", () => {
    expect(effectiveCurl({ index: 20 }, 10, "index")).toBe(30);
    expect(effectiveCurl({ index: 20 }, 10, "ring")).toBe(10);
    expect(effectiveCurl(undefined, 0, "thumb")).toBe(0);
  });
  it("merges per-finger values from the project or else from the remembered ones", () => {
    const stored = { rot: null, shift: null, curl: 5, curls: { index: 10 } };
    expect(mergeHandCorrections({ fingerCurls: { ring: 30 } }, stored)).toMatchObject({ fingerCurl: 5, fingerCurls: { ring: 30 } });
    expect(mergeHandCorrections({}, stored).fingerCurls).toEqual({ index: 10 });
  });
});

describe("legacy wrist-offset key", () => {
  const legacy = '{"a":[0,0,0.2588,0.9659],"b":[0.1,0,0,0.995]}';
  it("moves legacy entries over once; the new key wins where both exist", () => {
    const current = '{"a":{"rot":[0.5,0,0,0.866],"shift":null,"curl":0}}';
    const { all, migrate } = migrateLegacyCorrections(legacy, current);
    expect(migrate).toBe(true);
    expect(all.a.rot).toEqual([0.5, 0, 0, 0.866]);
    expect(all.b).toEqual({ rot: [0.1, 0, 0, 0.995], shift: null, curl: 0 });
  });
  it("does nothing when there is no legacy key", () => {
    const { all, migrate } = migrateLegacyCorrections(null, '{"a":{"curl":5}}');
    expect(migrate).toBe(false);
    expect(all).toEqual({ a: { rot: null, shift: null, curl: 5 } });
  });
  it("an explicit clear stays cleared: once migrated, the legacy key is gone and cannot come back", () => {
    // first load: migrate, then the caller deletes the legacy key
    let current: string | null = '{}';
    let legacyKey: string | null = legacy;
    const load = () => {
      const r = migrateLegacyCorrections(legacyKey, current);
      if (r.migrate) { current = JSON.stringify(r.all); legacyKey = null; }
      return r.all;
    };
    expect(load().a?.rot).toEqual([0, 0, 0.2588, 0.9659]);
    delete (JSON.parse(current!) as Record<string, unknown>).a; // 보정 모두 초기화
    const all = JSON.parse(current!) as Record<string, unknown>;
    delete all.a; current = JSON.stringify(all);
    expect(load().a).toBeUndefined(); // a legacy value would have returned here before the fix
    expect(mergeHandCorrections({ wristOffset: null }, load().a)).toMatchObject({ wristOffset: null });
  });
  it("a project saved with zeros keeps the remembered values only when it has none of its own", () => {
    expect(mergeHandCorrections({ wristOffset: null, wristShift: null, fingerCurl: 0 }, undefined)).toMatchObject({ wristOffset: null, fingerCurl: 0 });
  });
  it("keeps position corrections within the server's ±1 m", () => {
    expect(clampShift([1.5, -2, 0.3])).toEqual([1, -1, 0.3]);
    expect(parseHandCorrections('{"a":{"shift":[3,0,-9]}}').a.shift).toEqual([1, 0, -1]);
    expect(mergeHandCorrections({ wristShift: [5, 0, 0] }, undefined).wristShift).toEqual([1, 0, 0]);
  });
});

describe("project file formats", () => {
  it("reads the editor's own format as is", () => {
    const r = projectSettings({ settings: { side: "Left", start: 1 } });
    expect(r).toEqual({ settings: { side: "Left", start: 1 }, flat: false });
  });
  it("reads the flat Clip written by convert.py (side, start/end, arm)", () => {
    const r = projectSettings({ video: "v", side: "Left", start: 300, end: 359, fps: 60, any_hand: true, gap_limit_ms: 80, fbx_preset: "default", arm: { enabled: true, strength: 0.5, forearm: 12, skip: ["deltoid"], correct_from_wrist: true }, wrist_shift: [0.01, 0, 0], finger_curls: { index: 10 } });
    expect(r.flat).toBe(true);
    expect(r.settings).toMatchObject({ side: "Left", start: 300, end: 359, fps: 60, anyHand: true, gapLimit: 80, fbxPreset: "default", armForearm: 12, armSkip: ["deltoid"], wristShift: [0.01, 0, 0], fingerCurls: { index: 10 } });
    expect(r.settings.arm).toEqual({ enabled: true, strength: 0.5, correctFromWrist: true });
    expect("smoothing" in r.settings).toBe(false); // keys the file does not have are left to the defaults
  });
  it("resolves view=auto from the arm's first_person so the screen shows what is requested", () => {
    expect(projectSettings({ view: "auto", arm: { enabled: true, first_person: false } }).settings.view).toBe("third_person");
    expect(projectSettings({ view: "auto", arm: { enabled: true, first_person: true } }).settings.view).toBe("first_person");
    expect(projectSettings({ view: "first_person", arm: { enabled: true } }).settings.view).toBe("first_person");
    expect(projectSettings({ arm: { enabled: false } }).settings.view).toBe("third_person");
  });
  it("summarises what was restored", () => {
    expect(projectSummary({ side: "Left", start: 300, end: 359, arm: { enabled: true } })).toBe("왼손 · 300–359 · 팔 추적 켬");
    expect(projectSummary({ side: "Right", both: true, arm: { enabled: false } })).toBe("양손 · 구간 미지정 · 팔 추적 끔");
  });
});

describe("reachCovered", () => {
  it("covers only the same direction scaled down, never a per-axis smaller request", () => {
    const known = [[0.1, 0, -0.05]];
    expect(reachCovered(known, [0.1, 0, -0.05])).toBe(true);
    expect(reachCovered(known, [0.05, 0, -0.025])).toBe(true);
    expect(reachCovered(known, [0.05, 0, 0])).toBe(false); // one axis smaller on its own is a different shift
    expect(reachCovered(known, [0.05, 0, -0.05])).toBe(false);
    expect(reachCovered(known, [0.11, 0, -0.055])).toBe(false);
    expect(reachCovered(known, [-0.05, 0, 0.025])).toBe(false);
    expect(reachCovered(known, [0, 0.01, 0])).toBe(false);
    expect(reachCovered([], [0.01, 0, 0])).toBe(false);
    expect(reachCovered([], [0, 0, 0])).toBe(true);
  });
});

describe("makeGate", () => {
  it("drops replies that finish out of order or after a switch", () => {
    const g = makeGate();
    const a = g.next();
    const b = g.next();
    expect(g.valid(a)).toBe(false); // the newer request superseded it, even if it answers last
    expect(g.valid(b)).toBe(true);
    g.invalidate(); // video/project switch, undo, reset
    expect(g.valid(b)).toBe(false);
    const c = g.next();
    expect(g.valid(c)).toBe(true);
  });
});

describe("finger limit warnings and instant preview", () => {
  it("reads per-finger limit counts from the server warning", () => {
    expect(parseFingerLimits(["x", "손가락 관절 가동 범위 때문에 구부림 보정이 제한되었습니다: 검지 137개, 약지 981개, 소지 123개 관절 회전"])).toEqual({ index: 137, ring: 981, pinky: 123 });
    expect(parseFingerLimits(["손목 가동 범위 때문에 3개 프레임의 손목 회전을 제한했습니다"])).toEqual({});
    expect(parseFingerLimits(undefined)).toEqual({});
  });
  const hinges = {
    index1: { finger: "index" as const, axis: [1, 0, 0] as [number, number, number], share: 1, limits: [-30, 90] as [number, number] },
    index3: { finger: "index" as const, axis: [1, 0, 0] as [number, number, number], share: 0.7, limits: [-10, 80] as [number, number] },
    ring1: { finger: "ring" as const, axis: [0, 1, 0] as [number, number, number], share: 1, limits: [-30, 90] as [number, number] },
  };
  it("previews only fingers whose total changed, with the server's applied angle of the shown sample", () => {
    const zero = fingerTotals({}, 0);
    expect(fingerPreviewTurns(hinges, zero, zero, {})).toEqual([]);
    const turns = fingerPreviewTurns(hinges, fingerTotals({ index: 40 }, 10), fingerTotals({ index: 20 }, 10), { index1: 30, index3: 21 });
    expect(turns.map((t) => [t.role, t.want, t.applied])).toEqual([["index1", 50, 30], ["index3", 35, 21]]); // ring unchanged; tip joint takes 70%
    expect(fingerPreviewTurns(undefined, fingerTotals({ index: 5 }, 0), zero, undefined)).toEqual([]);
  });
  it("totals add the all-fingers value to each finger's own", () => {
    expect(fingerTotals({ index: 20, pinky: -5 }, 10)).toEqual({ thumb: 10, index: 30, middle: 10, ring: 10, pinky: 5 });
  });
});

describe("finger preview from the original angle (regression: fingers cut at a limit)", () => {
  // joint: tracked (original) flexion 10°, limits [-30, 90], share 1
  const joint = (now: number, applied: number, want: number) => fingerPreviewExtra({ now, applied, want, limits: [-30, 90] });
  // what the server would show for a request, starting from the original
  const server = (base: number, want: number) => Math.min(Math.max(base + want, Math.min(-30, base)), Math.max(90, base));
  it("+90 (cut at the limit) then 0 returns to the original, not 90° further", () => {
    const shown = server(10, 90); // 90, applied 80
    expect(shown).toBe(90);
    expect(joint(shown, shown - 10, 0)).toBe(-80); // the old rule subtracted the whole request: -90
    expect(shown + joint(shown, shown - 10, 0)).toBe(server(10, 0));
  });
  it("-90 then +90 lands where the server does", () => {
    const shown = server(10, -90); // -30
    expect(shown + joint(shown, shown - 10, 90)).toBe(server(10, 90));
  });
  it("own and all cancel: totals 30 → 0", () => {
    const shown = server(10, 30);
    expect(shown + joint(shown, 30, fingerTotals({ index: 30 }, -30).index)).toBe(10);
  });
  it("+22 then -22", () => {
    const shown = server(10, 22);
    expect(shown + joint(shown, 22, -22)).toBe(server(10, -22));
  });
  it("a tracked angle already past the limit is never pulled back", () => {
    // tracked 100° (beyond 90): a +20 request adds nothing, and opening to -20 works from the original
    expect(joint(100, 0, 20)).toBe(0);
    expect(100 + joint(100, 0, -20)).toBe(80);
  });
});

import { SPHERE_MAX_MM, SPHERE_MIN_MM, clampSphereMm, metersPerUnit, mmToWorld, parseSphereSizes, parseSphereText, worldToMm } from "./sizes";
describe("joint sphere size", () => {
  it("converts between mm and any rig's world unit", () => {
    expect(metersPerUnit(1)).toBe(1);
    expect(metersPerUnit(120)).toBe(0.01); // cm rig
    expect(metersPerUnit(1500)).toBe(0.01);
    expect(metersPerUnit(5000)).toBe(0.001); // mm rig
    expect(metersPerUnit(NaN)).toBe(1);
    expect(mmToWorld(10, 1)).toBeCloseTo(0.01);
    expect(mmToWorld(10, 0.01)).toBeCloseTo(1);
    expect(worldToMm(mmToWorld(7.5, 0.01), 0.01)).toBeCloseTo(7.5);
  });
  it("clamps extreme values to the safe range", () => {
    expect(clampSphereMm(0)).toBe(SPHERE_MIN_MM);
    expect(clampSphereMm(-5)).toBe(SPHERE_MIN_MM);
    expect(clampSphereMm(1e9)).toBe(SPHERE_MAX_MM);
    expect(clampSphereMm(12.34)).toBe(12.3);
    for (const v of [NaN, Infinity, "5", null, undefined]) expect(clampSphereMm(v)).toBeNull();
  });
  it("reads typed text safely", () => {
    expect(parseSphereText("")).toBeNull();
    expect(parseSphereText("  ")).toBeNull();
    expect(parseSphereText("abc")).toBeNull();
    expect(parseSphereText("15")).toBe(15);
    expect(parseSphereText("-3")).toBe(SPHERE_MIN_MM);
    expect(parseSphereText("999")).toBe(SPHERE_MAX_MM);
  });
  it("parses stored settings defensively", () => {
    expect(parseSphereSizes('{"finger":5,"other":15}')).toEqual({ finger: 5, other: 15, unit: null });
    expect(parseSphereSizes('{"finger":500,"other":-1}')).toEqual({ finger: SPHERE_MAX_MM, other: SPHERE_MIN_MM, unit: null });
    expect(parseSphereSizes("not json")).toEqual({ finger: null, other: null, unit: null });
    expect(parseSphereSizes(null)).toEqual({ finger: null, other: null, unit: null });
    expect(parseSphereSizes({ unit: 0.001 }).unit).toBe(0.001);
    expect(parseSphereSizes({ unit: 7 }).unit).toBeNull();
    expect(parseSphereSizes('[1,2]')).toEqual({ finger: null, other: null, unit: null });
    expect(parseSphereSizes({ finger: "x" })).toEqual({ finger: null, other: null, unit: null });
  });
});

describe("optional server features", () => {
  it("lists routes the server lacks so the editor can say its preview is approximate", () => {
    expect(missingOptionalFeatures({ paths: { "/api/axes": {}, "/api/reach": {}, "/api/arm_preview": {} } })).toEqual([]);
    expect(missingOptionalFeatures({ paths: { "/api/axes": {}, "/api/reach": {} } })).toEqual(["arm_preview"]);
    expect(missingOptionalFeatures({ paths: { "/api/axes": {} } })).toEqual(["arm_preview", "reach"]);
    expect(missingOptionalFeatures(null)).toEqual([]);
    expect(missingOptionalFeatures({})).toEqual([]);
  });
});
