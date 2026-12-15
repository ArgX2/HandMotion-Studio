import { describe, expect, it } from "vitest";
import { PerspectiveCamera, Vector3 } from "three";
import { cameraLimits, firstPersonBasis } from "./hand3d";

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

describe("firstPersonBasis", () => {
  it.each([1, -1])("projects left and right wrists in anatomical order (rig X sign %s)", (sign) => {
    const left = new Vector3(-sign, 1, 0);
    const right = new Vector3(sign, 1, 0);
    const center = left.clone().lerp(right, 0.5);
    const view = firstPersonBasis(new Vector3(0, 1, 0), right.clone().sub(left));
    const camera = new PerspectiveCamera(40, 1, 0.01, 100);
    camera.up.copy(view.up);
    camera.position.copy(center).addScaledVector(view.forward, -4).addScaledVector(view.up, 3);
    camera.lookAt(center);
    camera.updateMatrixWorld();
    expect(left.project(camera).x).toBeLessThan(0);
    expect(right.project(camera).x).toBeGreaterThan(0);
  });

  it("provides an upright camera for a hand-only rig facing forward", () => {
    const view = firstPersonBasis(new Vector3(0, 0, -1));
    expect(view.up.distanceTo(new Vector3(0, 1, 0))).toBeCloseTo(0);
  });
});
