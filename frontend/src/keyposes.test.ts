import { describe, expect, it } from "vitest";
import type { AxesResult } from "./api";
import { easeName, keyAt, poseLabel, withKeys, type KeyMotion, type PoseKey } from "./keyposes";

const motion = { count: 2, frames: [{ index1: [1, 0, 0, 0] }, { index1: [0, 1, 0, 0] }], nodes: { "7": [[0, 0, 1, 0], [0, 0, 0, 1]] }, translations: { "3": [[1, 2, 3], [4, 5, 6]] } } as unknown as KeyMotion;
const axes = {
  count: 2, frames: [{ time: 0, rotations: { index1: [9, 9, 9, 9], wrist: [0, 0, 0, 1] } }, { time: 1, rotations: null, missing: true }],
  arm: { nodes: [{ node: 7, role: "forearm" }, { node: 8, role: "x" }], translation_node: 3, frames: [{ q: [[5, 5, 5, 5], [6, 6, 6, 6]], t: null }, null] },
} as unknown as AxesResult;

describe("핵심 자세", () => {
  it("결과의 손가락과 팔을 핵심 자세 동작으로 바꾸고 나머지는 둔다", () => {
    const out = withKeys(axes, motion)!;
    expect(out.frames[0].rotations).toEqual({ index1: [1, 0, 0, 0], wrist: [0, 0, 0, 1] });
    expect(out.frames[1].missing).toBe(false);
    expect(out.arm!.frames[0]).toEqual({ q: [[0, 0, 1, 0], [6, 6, 6, 6]], t: [1, 2, 3] });
    expect(axes.frames[0].rotations!.index1).toEqual([9, 9, 9, 9]);
  });
  it("길이가 다르면 씌우지 않는다", () => expect(withKeys({ ...axes, count: 3 }, motion)).toBeNull());
  it("자세 이름을 한국어로 보여 준다", () => {
    expect(poseLabel("index+middle out")).toBe("검지·중지 폄");
    expect(poseLabel("fist")).toBe("주먹");
  });
  it("고른 속도 커브의 이름을 알아본다", () => {
    expect([[0.6, 0, 0.9, 0.7], [0.333, 0.333, 0.667, 0.667], [0.2, 0, 0.9, 0.7], { index: [0, 0, 1, 1] }, "hold" as const].map(easeName)).toEqual(["accelerate", "linear", "custom", "filmed", "hold"]);
  });
  it("지금 시점의 키를 찾는다", () => {
    const keys = [0, 10, 20].map((sample, key) => ({ key, sample })) as PoseKey[];
    expect([0, 9, 10, 25].map((s) => keyAt(keys, s))).toEqual([0, 0, 1, 2]);
  });
});
