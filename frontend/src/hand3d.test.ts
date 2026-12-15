import { describe, expect, it } from "vitest";
import { PerspectiveCamera, Vector3 } from "three";
import { FOV_MAX, FOV_MIN, cameraLimits, firstPersonBasis, inferEye, verticalFov } from "./hand3d";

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

describe("head camera", () => {
  const basis = firstPersonBasis(new Vector3(0, 0, 1), new Vector3(-1, 0, 0));

  it("converts a horizontal FOV to a clamped vertical FOV", () => {
    expect(verticalFov(90, 1)).toBeCloseTo(90);
    expect(verticalFov(85, 16 / 9)).toBeCloseTo(2 * Math.atan(Math.tan((85 * Math.PI) / 360) / (16 / 9)) * (180 / Math.PI));
    expect(verticalFov(200, 1)).toBeCloseTo(verticalFov(FOV_MAX, 1));
    expect(verticalFov(FOV_MIN - 30, 1)).toBeCloseTo(verticalFov(FOV_MIN, 1));
    expect(verticalFov(110, 0.1)).toBeLessThanOrEqual(120);
  });

  it("places the eye above and in front of the head bone, looking parallel to body forward", () => {
    const head = new Vector3(0, 1.6, 0);
    const eye = inferEye(basis, { bodyHeight: 1.8, headBone: head, headVerts: { top: 1.78, front: 0.12, side: 0 }, radius: 1 });
    expect(eye.y).toBeCloseTo(1.78 - 0.058 * 1.8);
    expect(eye.z).toBeCloseTo(0.12 + 0.005 * 1.8);
    expect(eye.x).toBeCloseTo(0);
  });

  it("falls back to shoulders and then to hands when there is no head", () => {
    const shoulders = [new Vector3(-0.2, 1.4, 0), new Vector3(0.2, 1.4, 0)];
    const fromShoulders = inferEye(basis, { bodyHeight: 1.8, shoulders, radius: 1 });
    expect(fromShoulders.y).toBeGreaterThan(1.4);
    expect(fromShoulders.z).toBeGreaterThan(0);
    const hands = inferEye(basis, { bodyHeight: 0.2, handsCenter: new Vector3(0, 0, 0), radius: 0.1 });
    expect(hands.z).toBeLessThan(0); // 손 뒤쪽
    expect(hands.y).toBeGreaterThan(0);
    expect(hands.y / -hands.z).toBeLessThan(0.3); // 정면에 가깝게 위쪽으로만 조금
  });
});
