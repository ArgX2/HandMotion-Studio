import { describe, expect, it } from "vitest";
import { PerspectiveCamera, Quaternion, Vector3 } from "three";
import { FOV_MAX, FOV_MIN, cameraLimits, addShift, composeTurn, eulerTurn, firstPersonBasis, inferEye, pendingTurn, turnDegrees, turnEuler, verticalFov, followArm } from "./hand3d";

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

describe("손목 보정 회전", () => {
  const about = (axis: Vector3, deg: number) => {
    const q = new Quaternion().setFromAxisAngle(axis.normalize(), (deg * Math.PI) / 180);
    return [q.x, q.y, q.z, q.w] as [number, number, number, number];
  };
  it("보정이 없으면 0도", () => {
    expect(turnDegrees(null)).toBe(0);
    expect(turnDegrees([0, 0, 0, 1])).toBeCloseTo(0);
  });
  it("회전 크기를 도로 돌려준다 (부호와 무관)", () => {
    expect(turnDegrees(about(new Vector3(0, 1, 0), 30))).toBeCloseTo(30);
    expect(turnDegrees(about(new Vector3(0, 1, 0), -30))).toBeCloseTo(30);
    expect(turnDegrees(about(new Vector3(1, 1, 0), 120))).toBeCloseTo(120);
  });
  it("보정이 없던 상태에서는 새로 돌린 만큼이 그대로 보정이 된다", () => {
    const turn = about(new Vector3(1, 0, 0), 40);
    const q = composeTurn(turn, null);
    q.forEach((v, i) => expect(v).toBeCloseTo(turn[i]));
  });
  it("같은 축으로 거듭 돌리면 각도가 더해진다", () => {
    const a = about(new Vector3(0, 1, 0), 25);
    expect(turnDegrees(composeTurn(a, composeTurn(a, null)))).toBeCloseTo(50);
    expect(turnDegrees(composeTurn(about(new Vector3(0, 1, 0), -25), composeTurn(a, null)))).toBeCloseTo(0);
  });
  it("새로 돌린 만큼은 월드 축으로 기존 보정 뒤에 곱해진다", () => {
    const first = about(new Vector3(0, 1, 0), 90);
    const turn = about(new Vector3(1, 0, 0), 90);
    const q = new Quaternion(...composeTurn(turn, first));
    const v = new Vector3(0, 0, 1).applyQuaternion(q);
    // 먼저 Y축 90도: z→x, 그다음 월드 X축 90도: x 는 그대로
    expect(v.x).toBeCloseTo(1);
    expect(v.y).toBeCloseTo(0);
    expect(v.z).toBeCloseTo(0);
  });
});

describe("손목 보정 X·Y·Z 각도", () => {
  it("보정이 없으면 0,0,0 이고 0,0,0 은 보정 없음", () => {
    expect(turnEuler(null)).toEqual([0, 0, 0]);
    expect(eulerTurn([0, 0, 0])).toBeNull();
  });
  it("한 축만 돌리면 그 축 각도만 나온다", () => {
    const [x, y, z] = turnEuler(eulerTurn([0, 35, 0]));
    expect(x).toBeCloseTo(0);
    expect(y).toBeCloseTo(35);
    expect(z).toBeCloseTo(0);
  });
  it("X·Y·Z 각도를 보정으로 바꿨다가 되돌리면 같은 값", () => {
    for (const deg of [[20, -30, 45], [-90, 10, 0], [5, 5, 5], [0, 0, -120]] as [number, number, number][]) {
      const back = turnEuler(eulerTurn(deg));
      deg.forEach((v, i) => expect(back[i]).toBeCloseTo(v, 6));
    }
  });
  it("기즈모로 돌린 회전도 X·Y·Z 로 읽을 수 있다", () => {
    const q = composeTurn(eulerTurn([0, 20, 0])!, eulerTurn([0, 15, 0]));
    expect(turnEuler(q)[1]).toBeCloseTo(35);
  });
});

describe("서버 결과가 못 따라온 보정(pendingTurn)", () => {
  it("화면 결과가 이미 같은 보정이면 얹을 것이 없다", () => {
    const q = eulerTurn([0, 30, 0]);
    expect(pendingTurn(q, q)).toBeNull();
    expect(pendingTurn(null, null)).toBeNull();
  });
  it("보정이 없던 결과 위에는 보정 전체를 얹는다", () => {
    const q = eulerTurn([0, 30, 0]);
    expect(turnEuler(pendingTurn(q, null))[1]).toBeCloseTo(30);
  });
  it("30도 반영된 결과 위에서 50도가 되려면 20도를 더 얹는다", () => {
    expect(turnEuler(pendingTurn(eulerTurn([0, 50, 0]), eulerTurn([0, 30, 0])))[1]).toBeCloseTo(20);
  });
  it("보정을 지웠으면 반영된 만큼을 되돌린다", () => {
    expect(turnEuler(pendingTurn(null, eulerTurn([0, 30, 0])))[1]).toBeCloseTo(-30);
  });
});

describe("손목 위치 보정(addShift)", () => {
  it("더하고, 모두 0이면 보정 없음", () => {
    expect(addShift(null, [0.01, 0, -0.02])).toEqual([0.01, 0, -0.02]);
    expect(addShift([0.01, 0, 0], [0.02, 0.01, 0])).toEqual([0.03, 0.01, 0]);
    expect(addShift([0.01, 0, 0], [-0.01, 0, 0])).toBeNull();
  });
});

describe("위치 보정 한계", () => {
  it("기즈모를 계속 끌어도 ±1m 를 넘지 않는다", () => {
    expect(addShift([0.9, 0, 0], [0.5, 0, -2])).toEqual([1, 0, -1]);
    expect(addShift([-0.95, 0, 0], [-0.2, 0, 0])).toEqual([-1, 0, 0]);
  });
});

import { Object3D } from "three";
import { pathLengthWorld } from "./hand3d";
import { estimateUnit, mmToWorld, metersPerUnit } from "./sizes";

/** 손목→가운뎃손가락 끝마디 사슬(미터 기준 0.09+0.045+0.027): 부모 스케일·단위만 달라진 합성 리그. */
function rigChain(unit: number, parentScale = 1) {
  const root = new Object3D();
  root.scale.setScalar(parentScale);
  const wrist = new Object3D();
  root.add(wrist);
  let o = wrist;
  for (const len of [0.09, 0.045, 0.027]) {
    const n = new Object3D();
    n.position.set(len / unit, 0, 0);
    o.add(n);
    o = n;
  }
  root.updateMatrixWorld(true);
  return { wrist, tip: o };
}

describe("model unit from a synthetic rig", () => {
  const cases: [string, number, number, number][] = [
    // 이름, 로컬 단위(1단위=몇 m), 부모 스케일, 기대 mpu
    ["미터 리그", 1, 1, 1],
    ["cm 리그", 0.01, 1, 0.01],
    ["mm 리그", 0.001, 1, 0.001],
    ["미터 리그에 부모 스케일 100", 1, 100, 0.01],
    ["cm 리그에 부모 스케일 0.01(월드는 미터)", 0.01, 0.01, 1],
  ];
  for (const [name, unit, scale, want] of cases) {
    it(`${name}: 손 뼈 길이로 단위를 맞춘다`, () => {
      const { wrist, tip } = rigChain(unit, scale);
      const len = pathLengthWorld(tip, wrist);
      const g = estimateUnit(len, 1000); // 반지름 1000(mm 리그 크기)이어도 손 길이가 우선
      expect(g.mpu).toBe(want);
      expect(g.source).toBe("hand");
      expect(g.confident).toBe(true);
      expect(g.handM! * 100).toBeCloseTo(16.2, 0);
    });
  }
  it("5mm 구는 어느 단위의 리그에서도 손 길이 대비 같은 비율이다", () => {
    const ratios = cases.map(([, unit, scale]) => {
      const { wrist, tip } = rigChain(unit, scale);
      const len = pathLengthWorld(tip, wrist);
      return mmToWorld(5, estimateUnit(len, 1).mpu) / len;
    });
    for (const r of ratios) expect(r).toBeCloseTo(ratios[0], 6);
  });
  it("예전 반지름 경계 규칙은 반지름 1000인 mm 리그에서 10배 작게 환산했다(그래서 손 길이를 우선한다)", () => {
    expect(metersPerUnit(1000)).toBe(0.01);
    const { wrist, tip } = rigChain(0.001);
    expect(estimateUnit(pathLengthWorld(tip, wrist), 1000).mpu).toBe(0.001);
  });
  it("손 길이가 사람 범위를 벗어나면 믿을 수 없다고 표시하고, 직접 고른 단위가 우선한다", () => {
    expect(estimateUnit(6.3, 1).confident).toBe(false); // 인치처럼 어중간한 단위
    expect(estimateUnit(null, 1).confident).toBe(false);
    expect(estimateUnit(null, 1).source).toBe("radius");
    const g = estimateUnit(162, 1000, 0.01);
    expect(g).toMatchObject({ mpu: 0.01, source: "manual", confident: true });
  });
  it("이어지지 않은 노드는 NaN", () => {
    expect(pathLengthWorld(new Object3D(), new Object3D())).toBeNaN();
  });
});

describe("followArm", () => {
  const rig = (detached: boolean) => {
    const root = new Object3D(), upper = new Object3D(), fore = new Object3D(), wrist = new Object3D();
    root.add(upper); upper.add(fore); fore.position.set(1, 0, 0);
    let branch: Object3D | undefined;
    if (detached) { branch = new Object3D(); branch.position.set(2, 0.5, 0); root.add(branch); branch.add(wrist); }
    else { fore.add(wrist); wrist.position.set(1, 0.5, 0); }
    root.updateMatrixWorld(true);
    return { upper, fore, wrist, branch };
  };
  const at = (o: Object3D) => o.getWorldPosition(new Vector3());

  for (const detached of [false, true]) {
    const name = detached ? "detached hand" : "hand under forearm";
    it(`${name}: arm reaches the target and keeps bone lengths and wrist facing`, () => {
      const { upper, fore, wrist, branch } = rig(detached);
      const lengths = [at(fore).distanceTo(at(upper)), at(wrist).distanceTo(at(fore))];
      const facing = wrist.getWorldQuaternion(new Quaternion());
      const target = new Vector3(0.8, 1.1, 0.6);
      followArm(upper, fore, wrist, target, branch);
      expect(at(wrist).distanceTo(target)).toBeLessThan(1e-6);
      expect(at(fore).distanceTo(at(upper))).toBeCloseTo(lengths[0]);
      expect(at(wrist).distanceTo(at(fore))).toBeCloseTo(lengths[1]);
      expect(wrist.getWorldQuaternion(new Quaternion()).angleTo(facing)).toBeLessThan(1e-5);
    });

    it(`${name}: stops at full reach instead of stretching`, () => {
      const { upper, fore, wrist, branch } = rig(detached);
      const l1 = at(fore).distanceTo(at(upper)), l2 = at(wrist).distanceTo(at(fore));
      followArm(upper, fore, wrist, new Vector3(20, 3, 0), branch);
      expect(at(wrist).distanceTo(at(upper))).toBeLessThanOrEqual(l1 + l2 + 1e-9);
      expect(at(wrist).distanceTo(at(fore))).toBeCloseTo(l2);
    });
  }
});
