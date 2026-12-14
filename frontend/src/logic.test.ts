import { describe, expect, it } from "vitest";
import type { RawFrame, Hand } from "./api";
import {
  followSingleHand,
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
