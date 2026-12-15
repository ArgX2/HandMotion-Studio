import { describe, expect, it } from "vitest";
import { cameraLimits } from "./hand3d";

describe("cameraLimits", () => {
  // 0.01배, 1배, 100배 리그: 줌아웃 한계 안에서 항상 far 클리핑 안쪽이어야 한다.
  for (const radius of [0.002, 0.2, 20, 500]) {
    it(`radius ${radius}: max zoom-out stays inside far plane`, () => {
      const l = cameraLimits(radius);
      expect(l.maxDistance + l.maxPan + radius).toBeLessThan(l.far);
      expect(l.minDistance).toBeGreaterThan(l.near);
      expect(l.far / l.near).toBeLessThan(1e5);
      expect(l.maxDistance).toBeGreaterThan(radius * 3.2); // 기본 거리보다 멀리 갈 수 있다
    });
  }
});
