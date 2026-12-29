import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { TransformControls } from "three/examples/jsm/controls/TransformControls.js";
import type { ArmFrame, ArmResult, CompositeTrack, RigNode } from "./api";
import { clampShift, fingerPreviewExtra } from "./logic";
import { estimateUnit, isFingerRole, mmToWorld, worldToMm, type UnitGuess } from "./sizes";

const boneLabel = (name: string) => name.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/:/g, " ");
const WRIST_NAME = /(?:^|[_.\s-])(?:hand|wrist)(?:[_.\s-]+(?:[rl]|left|right|\d+))*$/i;

/** 리그 크기(반지름)에 맞춘 카메라 한계. 0.01배·100배 리그에서도 줌아웃 후 클리핑되지 않게 한다. */
export function cameraLimits(radius: number) {
  const r = Math.max(radius, 1e-6);
  return { near: r / 200, far: r * 120, minDistance: r * 0.05, maxDistance: r * 25, maxPan: r * 6 };
}

/**
 * 손목을 target(월드)으로 옮길 때 상완·전완을 2본 IK 로 함께 돌린다. 손목만 옮기면 메시가 껌처럼 늘어나므로 본 길이는 그대로 두고,
 * 팔이 닿지 않는 곳은 닿는 데까지만 간다. 손목의 월드 방향은 유지한다. 손이 전완 아래에 없으면(Blender 내보내기의 별도 손 가지)
 * 그 가지의 루트 branch 를 손목이 간 만큼 함께 옮긴다.
 */
export function followArm(upper: THREE.Object3D, fore: THREE.Object3D, wrist: THREE.Object3D, target: THREE.Vector3, branch?: THREE.Object3D) {
  const at = (o: THREE.Object3D) => o.getWorldPosition(new THREE.Vector3());
  const turn = (o: THREE.Object3D, from: THREE.Vector3, to: THREE.Vector3) => {
    const world = new THREE.Quaternion().setFromUnitVectors(from.clone().normalize(), to.clone().normalize());
    const parent = o.parent ? o.parent.getWorldQuaternion(new THREE.Quaternion()) : new THREE.Quaternion();
    o.quaternion.premultiply(parent.clone().invert().multiply(world).multiply(parent));
    o.updateWorldMatrix(true, true);
    return world;
  };
  upper.updateWorldMatrix(true, true);
  wrist.updateWorldMatrix(true, false);
  const s = at(upper), e = at(fore), w = at(wrist);
  const facing = wrist.getWorldQuaternion(new THREE.Quaternion());
  const l1 = e.distanceTo(s), l2 = w.distanceTo(e);
  const ray = target.clone().sub(s);
  if (l1 < 1e-9 || l2 < 1e-9 || ray.lengthSq() < 1e-18) return;
  const u = ray.clone().normalize();
  // 완전히 편 자세에서는 굽힘 면이 사라지므로 아주 조금 남긴다. 이미 그보다 펴져 있으면 그 길이까지는 허용한다.
  const longest = Math.max((l1 + l2) * 0.999, Math.min(w.distanceTo(s), l1 + l2));
  const d = Math.min(Math.max(ray.length(), Math.abs(l1 - l2) * 1.001), longest);
  const pole = e.clone().sub(s).addScaledVector(u, -e.clone().sub(s).dot(u));
  if (pole.length() < 1e-4 * l1) {
    pole.crossVectors(u, new THREE.Vector3(1, 0, 0));
    if (pole.lengthSq() < 1e-6) pole.crossVectors(u, new THREE.Vector3(0, 0, 1));
  }
  pole.normalize();
  const along = (l1 * l1 - l2 * l2 + d * d) / (2 * d);
  const elbow = s.clone().addScaledVector(u, along).addScaledVector(pole, Math.sqrt(Math.max(l1 * l1 - along * along, 0)));
  const reached = s.clone().addScaledVector(u, d);
  const first = turn(upper, e.clone().sub(s), elbow.clone().sub(s));
  turn(fore, w.clone().sub(e).applyQuaternion(first), reached.clone().sub(elbow));
  if (branch?.parent) {
    branch.parent.updateWorldMatrix(true, false);
    const moved = at(branch).add(reached).sub(w);
    branch.position.copy(branch.parent.worldToLocal(moved));
    branch.updateWorldMatrix(true, true);
  }
  wrist.parent?.updateWorldMatrix(true, false);
  const parent = wrist.parent ? wrist.parent.getWorldQuaternion(new THREE.Quaternion()) : new THREE.Quaternion();
  wrist.quaternion.copy(parent.invert().multiply(facing));
  wrist.updateWorldMatrix(false, true);
}

/** 머리 시점 시야각(수평, 도). 60~110 범위, 기본 85. */
export type Quat4 = [number, number, number, number];

/** 손목 보정 회전 두 개를 합친다. 새로 돌린 만큼(turn)을 기존 보정(offset) 위에 월드 축으로 더한다. */
export function composeTurn(turn: Quat4, offset: Quat4 | null): Quat4 {
  const q = new THREE.Quaternion(...turn).multiply(new THREE.Quaternion(...(offset ?? [0, 0, 0, 1]))).normalize();
  return [q.x, q.y, q.z, q.w];
}

/** 보정 회전을 월드 X·Y·Z 각도(도, three.js 오일러 XYZ 순서)로 바꾼다. 없으면 [0,0,0]. */
export function turnEuler(q: Quat4 | null): [number, number, number] {
  if (!q) return [0, 0, 0];
  const e = new THREE.Euler().setFromQuaternion(new THREE.Quaternion(...q).normalize(), "XYZ");
  return [e.x, e.y, e.z].map((v) => (v * 180) / Math.PI) as [number, number, number];
}

/** 월드 X·Y·Z 각도(도)를 보정 회전으로. 모두 0이면 보정 없음(null). */
export function eulerTurn(deg: [number, number, number]): Quat4 | null {
  if (deg.every((v) => Math.abs(v) < 1e-9)) return null;
  const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(...(deg.map((v) => (v * Math.PI) / 180) as [number, number, number]), "XYZ"));
  return [q.x, q.y, q.z, q.w];
}

/** 보정 회전의 역회전. */
export function invertTurn(q: Quat4 | null): Quat4 | null {
  if (!q) return null;
  const r = new THREE.Quaternion(...q).normalize().invert();
  return [r.x, r.y, r.z, r.w];
}

/** 이미 화면에 반영된 보정(applied) 위에 더 얹어야 하는 회전: current = pending * applied. 없으면 null. */
export function pendingTurn(current: Quat4 | null, applied: Quat4 | null): Quat4 | null {
  const q = composeTurn(current ?? [0, 0, 0, 1], invertTurn(applied));
  return turnDegrees(q) < 1e-6 ? null : q;
}

export type Vec3 = [number, number, number];

/** 위치 보정(미터)을 더한다. 모두 0이면 null. */
export function addShift(a: Vec3 | null, b: Vec3): Vec3 | null {
  const s: Vec3 = clampShift([(a?.[0] ?? 0) + b[0], (a?.[1] ?? 0) + b[1], (a?.[2] ?? 0) + b[2]]);
  return s.every((v) => Math.abs(v) < 1e-9) ? null : s;
}

/** 보정 회전의 크기(도). 없으면 0. */
export function turnDegrees(q: Quat4 | null): number {
  if (!q) return 0;
  const w = Math.min(1, Math.abs(new THREE.Quaternion(...q).normalize().w));
  return (2 * Math.acos(w) * 180) / Math.PI;
}

/** 전완 축 비틀기 중 전완이 맡는 몫. wristfix.py 의 ROLL_SHARE 와 같은 값이다. */
export const ROLL_SHARE = 0.65;
export const FOV_MIN = 60;
export const FOV_MAX = 110;
export const FOV_DEFAULT = 85;
/** 자유 카메라의 수직 시야각(도). */
const FREE_VFOV = 40;
/** 몸통·몸체의 미리보기 투명도 배율(팔·손은 1배). 내보내는 GLB에는 영향이 없다. */
export const BODY_FACTOR = 0.28;

/** 수평 시야각 → 수직 시야각(도). 세로로 아주 긴 화면에서도 비정상적으로 넓어지지 않게 제한한다. */
export function verticalFov(horizontalDeg: number, aspect: number) {
  const h = Math.min(FOV_MAX, Math.max(FOV_MIN, horizontalDeg)) * Math.PI / 360;
  const v = (2 * Math.atan(Math.tan(h) / Math.max(aspect, 0.2)) * 180) / Math.PI;
  return Math.min(120, Math.max(10, v));
}

/**
 * 머리 시점 카메라 위치 추정. 머리 메시/본이 있으면 눈 높이·얼굴 앞면에서, 머리가 없으면
 * 어깨 → 손 순으로 추정한다. up/forward/right 는 몸 기준 축이고 눈은 정면(몸 앞쪽)을 평행하게 본다.
 */
export function inferEye(
  basis: { forward: THREE.Vector3; right: THREE.Vector3; up: THREE.Vector3 },
  input: {
    bodyHeight: number;
    headBone?: THREE.Vector3;
    headVerts?: { top: number; front: number; side: number }; // basis 축 좌표
    shoulders?: THREE.Vector3[];
    handsCenter?: THREE.Vector3;
    radius: number;
  },
) {
  const { forward, right, up } = basis;
  const at = (base: THREE.Vector3, f: number, u: number, r = 0) =>
    base.clone().addScaledVector(forward, f).addScaledVector(up, u).addScaledVector(right, r);
  const h = input.bodyHeight;
  if (input.headBone && input.headVerts) {
    const base = input.headBone;
    const v = input.headVerts;
    // 카메라는 눈 높이에서 얼굴 표면 바로 앞에 둬 반투명 머리가 렌즈를 가리지 않게 한다.
    return at(base, v.front + 0.005 * h - base.dot(forward), v.top - 0.058 * h - base.dot(up), v.side - base.dot(right));
  }
  if (input.headBone) return at(input.headBone, 0.02 * h, 0.05 * h);
  if (input.shoulders && input.shoulders.length >= 2) {
    const mid = input.shoulders[0].clone().add(input.shoulders[1]).multiplyScalar(0.5);
    const width = input.shoulders[0].distanceTo(input.shoulders[1]);
    return at(mid, 0.2 * width, 0.55 * width);
  }
  const c = input.handsCenter ?? new THREE.Vector3();
  const d = input.radius * 4;
  return at(c, -d, d * Math.tan((14 * Math.PI) / 180));
}

export function firstPersonBasis(forwardHint: THREE.Vector3, wristSpan?: THREE.Vector3) {
  const worldUp = new THREE.Vector3(0, 1, 0);
  const right = wristSpan?.clone().normalize();
  const forward = forwardHint.clone().normalize();
  if (right?.lengthSq()) forward.addScaledVector(right, -forward.dot(right));
  if (forward.lengthSq() < 1e-6) {
    forward.set(0, 0, -1);
    if (right?.lengthSq()) {
      if (Math.abs(forward.dot(right)) > 0.9) forward.set(0, 1, 0);
      forward.addScaledVector(right, -forward.dot(right));
    }
  }
  forward.normalize();
  const cameraRight = right?.lengthSq()
    ? right
    : forward.clone().cross(Math.abs(forward.dot(worldUp)) > 0.9 ? new THREE.Vector3(0, 0, -1) : worldUp).normalize();
  return { forward, right: cameraRight, up: cameraRight.clone().cross(forward).normalize() };
}

function floorGrid() {
  const positions: number[] = [];
  const colors: number[] = [];
  const minor = new THREE.Color(0x343c46);
  const major = new THREE.Color(0x56626e);
  const center = new THREE.Color(0x75818d);
  const line = (a: number[], b: number[], index: number) => {
    positions.push(...a, ...b);
    const c = index === 0 ? center : index % 4 === 0 ? major : minor;
    colors.push(c.r, c.g, c.b, c.r, c.g, c.b);
  };
  for (let i = -24; i <= 24; i++) {
    const x = i / 2;
    for (let j = -10; j < 24; j++) line([x, 0, j / 2], [x, 0, (j + 1) / 2], i);
  }
  for (let j = -10; j <= 24; j++) line([-12, 0, j / 2], [12, 0, j / 2], j);
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  return new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ vertexColors: true }));
}

export interface Layers3D {
  mesh: boolean;
  joints: boolean;
  grid?: boolean;
  /** 머리 시점 정면의 기준 큐브(3×3) */
  cubes?: boolean;
  meshOpacity?: number;
  /** 관절 구 반지름(mm). null/없음이면 자동 크기. 손가락 관절과 그 밖(팔·몸통)을 따로 둔다. */
  sphereFingerMm?: number | null;
  sphereOtherMm?: number | null;
  /** 직접 고른 모델 단위(1 단위가 몇 m). null/없음이면 손 뼈 길이로 자동 추정. */
  unitMpu?: number | null;
}

/** tip 에서 조상 root 까지 부모 사슬의 월드 거리 합(뼈 길이의 합). 사슬이 이어지지 않으면 NaN. */
export function pathLengthWorld(tip: THREE.Object3D, root: THREE.Object3D): number {
  tip.updateWorldMatrix(true, false);
  const a = new THREE.Vector3();
  const b = new THREE.Vector3();
  let sum = 0;
  for (let o: THREE.Object3D | null = tip; o && o !== root; o = o.parent) {
    if (!o.parent) return NaN;
    sum += o.getWorldPosition(a).distanceTo(o.parent.getWorldPosition(b));
  }
  return sum;
}

/** GLB 리그를 그리고 역할별 로컬 회전(XYZW)을 적용하는 Three.js 뷰어. */
export class Hand3D {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(40, 1, 0.001, 100);
  private controls: OrbitControls;
  /** 머리 시점 카메라를 쓰는 중(첫 마우스 조작에서 자유 카메라로 넘어간다). */
  private fixed = false;
  /** 머리 시점의 수평 시야각(도). 자유 카메라로 넘어간 뒤에도 구도를 유지하려고 같은 값을 쓴다. */
  private hfov = FOV_DEFAULT;
  private headLens = false;
  private head: { eye: THREE.Vector3; target: THREE.Vector3 } | null = null;
  private bodyMeshes: THREE.Mesh[] = [];
  private bodyMaterials = new Map<THREE.Material, THREE.Material>();
  private emphasisSig = "";
  private root: THREE.Object3D | null = null;
  private meshMaterials = new Map<THREE.Material, { opacity: number; transparent: boolean; depthWrite: boolean }>();
  private objs = new Map<number, THREE.Object3D>();
  private nodes: RigNode[] = [];
  private rest = new Map<number, THREE.Quaternion>();
  private restPos = new Map<number, THREE.Vector3>();
  private restScale = new Map<number, THREE.Vector3>();
  private clips: THREE.AnimationClip[] = [];
  private mixer: THREE.AnimationMixer | null = null;
  private baseIndex: number | null = null;
  private lines = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ vertexColors: true }));
  private points = new THREE.Points(
    new THREE.BufferGeometry(),
    new THREE.PointsMaterial({ size: 9, sizeAttenuation: false, vertexColors: true }),
  );
  private solidCap = 0;
  private bones: THREE.InstancedMesh | null = null;
  private knuckles: THREE.InstancedMesh | null = null;
  private roleOf = new Map<number, string>();
  /** 팔 추적이 마지막으로 움직인 노드: 다음 자세 전에 기준 자세로 되돌린다. */
  private armDriven = new Set<number>();
  private highlight: string | null = null;
  private selected = new Set<string>();
  private center = new THREE.Vector3();
  private radius = 0.2;
  private viewBasis = firstPersonBasis(new THREE.Vector3(0, 0, -1));
  private grid = floorGrid();
  private axes = new THREE.AxesHelper(1);
  private guides = new THREE.Group();
  private cubes = new THREE.Group();
  private ambient = new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.6);
  private sun = new THREE.DirectionalLight(0xffffff, 1.4);
  private raf = 0;
  private disposed = false;
  /** 손목 기즈모로 돌린 만큼(월드 축 회전)이 확정될 때 호출된다. */
  onWristTurn: (turn: Quat4) => void = () => {};
  /** 기즈모 드래그가 시작될 때(재생 중이면 멈추게 하려고) 호출된다. */
  onWristDragStart: () => void = () => {};
  /** 기즈모 드래그가 끝났을 때(놓았을 때) 호출된다. */
  onWristDragEnd: () => void = () => {};
  /** 이동 기즈모로 옮긴 만큼(월드 축, 미터)이 확정될 때 호출된다. */
  onWristShift: (delta: Vec3) => void = () => {};
  private gizmoMode: "rotate" | "translate" = "rotate";
  private dragFrom = new THREE.Vector3();
  /** 서버 결과가 아직 반영하지 못한 손목 보정: 새 결과가 올 때까지 화면이 보정 전 포즈로 돌아가지 않게 얹어 둔다. */
  private pending: { node: number; q: THREE.Quaternion } | null = null;
  /** 서버 결과가 아직 반영하지 못한 손목 위치 보정(월드 축, 미터): 결과가 올 때까지 손목을 그만큼 옮겨 보여 준다. */
  /** 서버 결과가 아직 반영하지 못한 손가락 구부림: 관절마다 hinge 축 둘레로 더 돌려 보여 준다(관절 한계는 근사). */
  private pendingFingers: { node: number; axis: THREE.Vector3; want: number; applied: number; limits: [number, number] }[] = [];
  private pendingShift: { node: number; d: THREE.Vector3 } | null = null;
  private dragWorld = new THREE.Vector3();
  /** 이미 팔이 닿는 것으로 확인된 위치 보정의 범위(월드 축, 미터)와 지금 저장된 값: 끄는 동안 미리보기를 이 안으로 제한한다. */
  private moveMin: Vec3 | null = null;
  private moveMax: Vec3 | null = null;
  private moveBase: Vec3 = [0, 0, 0];
  private dashLine: THREE.Line | null = null;
  private dragFore: { obj: THREE.Object3D; local: THREE.Quaternion } | null = null;
  /** 마지막으로 적용한 포즈들의 팔 전완 본(양팔이면 여러 개): 손목의 조상인 것이 그 손의 전완이다. */
  private forearms = new Set<number>();
  private arms: { upper: number; fore: number; translation: number | null }[] = [];
  /** 끌기를 시작할 때의 팔·손목 로컬 값. 입력마다 여기서 다시 풀어 팔꿈치가 흘러가지 않게 한다. */
  private dragArm: { obj: THREE.Object3D; q: THREE.Quaternion; p: THREE.Vector3 }[] = [];
  /** 끄는 중 도달 한계에 닿았는지가 바뀔 때 호출된다. */
  onMoveLimit: (hit: boolean) => void = () => {};
  private moveHit = false;
  /** 머리 시점으로 바꿨는데 손목이 화면 밖이라 자유 카메라로 되돌릴 때(이유 문구와 함께) 호출된다. */
  onHeadBlocked: (reason: string) => void = () => {};
  /** 서버가 계산해 준 이 표본의 실제 팔·손목 자세. 있으면 근사(전완 몫·손목 이동)보다 우선한다. */
  private exact: { nodes: { node: number; q: number[] }[]; translation?: { node: number; t: number[] }; wrist?: { node: number; q: number[] } } | null = null;
  /** 끄는 동안 값이 바뀔 때(최대 약 80ms 간격) 호출된다: 회전은 월드 회전 q, 이동은 지금 보이는 총 이동. */
  onDragPreview: (info: { kind: "rotate"; q: Quat4 } | { kind: "translate"; delta: Vec3 }) => void = () => {};
  private dragPreviewAt = 0;
  private lastDragInfo: { kind: "rotate"; q: Quat4 } | { kind: "translate"; delta: Vec3 } | null = null;
  private dragPreviewTimer: ReturnType<typeof setTimeout> | null = null;
  private emitDragPreview(info: { kind: "rotate"; q: Quat4 } | { kind: "translate"; delta: Vec3 }) {
    const fire = () => { this.dragPreviewAt = performance.now(); this.dragPreviewTimer = null; this.onDragPreview(info); };
    if (this.dragPreviewTimer) clearTimeout(this.dragPreviewTimer);
    const wait = Math.max(0, 80 - (performance.now() - this.dragPreviewAt));
    if (wait === 0) fire(); else this.dragPreviewTimer = setTimeout(fire, wait);
  }

  /** 이 정확한 자세가 어떤 끌기 입력(이동: 총 이동 d, 회전: 월드 회전 q)에 대한 것인지. 지금 입력과 다르면 차이만큼을 위에 얹어 최신 입력을 따른다. */
  private exactKey: number[] | null = null;
  /**
   * 평면 이동 보조: 머리 시점처럼 평면 핸들(XY·YZ·XZ)이 화면과 거의 나란해 잡히지 않을 때, 손목 둘레의 고리를 끌면 고른 평면에서 이동한다.
   * 일반 핸들 위에 있을 때는 그 핸들이 우선한다.
   */
  private assistPlane: "XY" | "YZ" | "XZ" | null = null;
  private assistRing: THREE.Mesh | null = null;
  private static readonly ASSIST_PX = 54;
  setPlaneAssist(plane: "XY" | "YZ" | "XZ" | null) {
    this.assistPlane = plane;
    if (!plane) {
      if (this.assistRing) { this.scene.remove(this.assistRing); this.assistRing.geometry.dispose(); (this.assistRing.material as THREE.Material).dispose(); this.assistRing = null; }
      this.renderer.domElement.style.cursor = "";
    }
  }
  /** 손목의 화면 위치에서 pointer(NDC)까지의 거리(CSS px). */
  private pxFromWrist(pointer: { x: number; y: number }): number {
    const o = this.gizmoWrist == null ? null : this.objs.get(this.gizmoWrist);
    if (!o) return Infinity;
    o.updateWorldMatrix(true, false);
    const p = o.getWorldPosition(new THREE.Vector3());
    if (p.clone().applyMatrix4(this.camera.matrixWorldInverse).z > 0) return Infinity;
    const n = p.project(this.camera);
    return Math.hypot((n.x - pointer.x) * this.host.clientWidth / 2, (n.y - pointer.y) * this.host.clientHeight / 2);
  }
  private updateAssistRing() {
    if (!this.assistPlane || !this.gizmo || this.gizmoMode !== "translate" || this.gizmoWrist == null) { if (this.assistRing) this.assistRing.visible = false; return; }
    const o = this.objs.get(this.gizmoWrist);
    if (!o) return;
    if (!this.assistRing) {
      this.assistRing = new THREE.Mesh(new THREE.RingGeometry(0.92, 1, 48), new THREE.MeshBasicMaterial({ color: 0xff9a1a, transparent: true, opacity: 0.85, depthTest: false, side: THREE.DoubleSide }));
      this.assistRing.renderOrder = 12;
      this.scene.add(this.assistRing);
    }
    o.updateWorldMatrix(true, false);
    const p = o.getWorldPosition(new THREE.Vector3());
    const dist = p.distanceTo(this.camera.position);
    const worldPerPx = (2 * Math.tan((this.camera.fov * Math.PI) / 360) * dist) / Math.max(1, this.host.clientHeight);
    this.assistRing.position.copy(p);
    this.assistRing.quaternion.copy(this.camera.quaternion);
    this.assistRing.scale.setScalar(Hand3D.ASSIST_PX * worldPerPx);
    this.assistRing.visible = true;
  }
  /** 마지막 끌기 입력(놓은 뒤에도 정확한 자세가 새로 올 때까지 유지). */
  private follow: { mode: "translate" | "rotate"; cur: number[] } | null = null;
  setExactPose(p: { nodes: { node: number; q: number[] }[]; translation?: { node: number; t: number[] }; wrist?: { node: number; q: number[] } } | null, key: number[] | null = null) {
    this.exact = p;
    this.exactKey = p ? key : null;
    if (!p) this.follow = null;
    if (this.dragging && p) { this.applyExact(); this.refreshGeometry(); }
  }

  /** 끄는 중 정확한 자세(옛 입력 기준)를 적용한 뒤, 지금 입력과의 차이를 손목에 얹는다. */
  private applyExactFollowing(wrist: THREE.Object3D, mode: "translate" | "rotate", cur: number[]) {
    this.applyExact();
    const k = this.exactKey;
    if (!k || !wrist.parent) return;
    if (mode === "translate") {
      const r = new THREE.Vector3(cur[0] - k[0], cur[1] - k[1], cur[2] - k[2]);
      if (r.length() < 1e-6) return;
      wrist.updateWorldMatrix(true, false);
      this.moveWrist(wrist, wrist.getWorldPosition(new THREE.Vector3()).add(r));
    } else {
      const qk = new THREE.Quaternion(k[0], k[1], k[2], k[3]);
      const qc = new THREE.Quaternion(cur[0], cur[1], cur[2], cur[3]);
      const r = qc.multiply(qk.invert());
      if (Math.abs(r.w) > 1 - 1e-9) return;
      const pw = wrist.parent.getWorldQuaternion(new THREE.Quaternion());
      wrist.quaternion.premultiply(pw.clone().invert().multiply(r).multiply(pw));
    }
    wrist.updateMatrixWorld(true);
  }

  private applyExact() {
    const e = this.exact;
    if (!e) return;
    // 끌면서 손목 본의 로컬 위치를 직접 옮겨 두었다면 먼저 원래대로 돌린다: 정확한 팔 자세가 손목을 데려가므로 중복되면 놓을 때 되튄다.
    if (this.gizmoWrist != null) {
      const w = this.objs.get(this.gizmoWrist);
      const rp = this.restPos.get(this.gizmoWrist);
      if (w && rp) w.position.copy(rp);
    }
    for (const n of e.nodes) {
      const o = this.objs.get(n.node);
      if (o && n.q.length === 4) { o.quaternion.set(n.q[0], n.q[1], n.q[2], n.q[3]); this.armDriven.add(n.node); }
    }
    if (e.translation) {
      const o = this.objs.get(e.translation.node);
      if (o) { o.position.set(e.translation.t[0], e.translation.t[1], e.translation.t[2]); this.armDriven.add(e.translation.node); }
    }
    if (e.wrist) {
      const o = this.objs.get(e.wrist.node);
      if (o) { o.quaternion.set(e.wrist.q[0], e.wrist.q[1], e.wrist.q[2], e.wrist.q[3]); this.driven.add(e.wrist.node); }
    }
    this.root?.updateMatrixWorld(true);
  }
  /** 카메라가 움직였을 때(사용자가 돌리거나 옮길 때, 손목 맞춤으로 옮길 때) 호출된다. */
  onViewChange: () => void = () => {};
  private viewChanged = () => this.onViewChange();
  private gizmo: TransformControls | null = null;
  private gizmoProxy = new THREE.Object3D();
  private gizmoWrist: number | null = null;
  private dragging = false;
  private dragBase: { local: THREE.Quaternion; parent: THREE.Quaternion } | null = null;
  private layers: Layers3D = { mesh: true, joints: true };
  onPick: (role: string | null) => void = () => {};
  /** 머리 시점에서 마우스로 카메라를 움직이기 시작해 자유 카메라로 바뀌었을 때. */
  onCameraFree: () => void = () => {};

  constructor(private host: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    host.appendChild(this.renderer.domElement);
    this.sun.position.set(1, 2, 3);
    this.scene.add(this.ambient, this.sun, this.sun.target);
    this.lines.frustumCulled = false;
    this.points.frustumCulled = false;
    this.lines.visible = this.points.visible = false;
    this.scene.add(this.lines, this.points);
    this.guides.add(this.grid, this.axes);
    this.guides.visible = false;
    this.scene.add(this.guides, this.cubes);
    this.controls = this.makeControls();
    const dom = this.renderer.domElement;
    dom.addEventListener("pointerdown", this.pointerDown, true);
    dom.addEventListener("wheel", this.leaveHead, { capture: true, passive: true });
    dom.addEventListener("pointerup", this.pick);
    const loop = () => {
      if (this.disposed) return;
      this.raf = requestAnimationFrame(loop);
      this.resize();
      this.followGizmo();
      this.updateAssistRing();
      this.renderer.render(this.scene, this.camera);
    };
    loop();
  }

  private resize() {
    const w = this.host.clientWidth;
    const h = this.host.clientHeight;
    const c = this.renderer.domElement;
    if (w && h && (c.width !== Math.floor(w * this.renderer.getPixelRatio()) || c.height !== Math.floor(h * this.renderer.getPixelRatio()))) {
      this.renderer.setSize(w, h, false);
      c.style.width = "100%";
      c.style.height = "100%";
      this.camera.aspect = w / h;
      this.applyFov();
    }
  }

  /** 모든 3D 뷰 공통 마우스: 왼쪽 드래그 회전, 가운데 드래그 이동, 오른쪽 드래그·휠 확대/축소. */
  private makeControls() {
    const c = new OrbitControls(this.camera, this.renderer.domElement);
    c.enableDamping = false;
    c.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.DOLLY };
    c.touches = { ONE: THREE.TOUCH.ROTATE, TWO: THREE.TOUCH.DOLLY_PAN };
    c.addEventListener("change", this.clampPan);
    c.addEventListener("change", this.viewChanged);
    return c;
  }

  private applyFov() {
    this.camera.fov = this.headLens ? verticalFov(this.hfov, this.camera.aspect) : FREE_VFOV;
    this.camera.updateProjectionMatrix();
    this.placeCubes();
  }

  /** 머리 시점 수평 시야각(도, 60~110). */
  setFov(deg: number) {
    this.hfov = Math.min(FOV_MAX, Math.max(FOV_MIN, deg));
    this.applyFov();
  }

  /** 머리 시점 카메라(눈 위치)에서 첫 조작이 오면 지금 구도 그대로 자유 카메라로 넘긴다. */
  private leaveHead = () => {
    if (!this.fixed) return;
    this.fixed = false;
    this.onCameraFree();
  };

  private pointerDown = (e: PointerEvent) => {
    this.downAt = { x: e.clientX, y: e.clientY, button: e.button };
    // 조작 핸들을 잡는 클릭은 카메라 조작이 아니므로 머리 시점을 해제하지 않는다(핸들 위에 마우스가 올라가 있으면 TransformControls.axis 가 설정되어 있다).
    if (this.gizmo && (this.gizmo as unknown as { axis: string | null }).axis) return;
    this.leaveHead();
  };
  private downAt: { x: number; y: number; button: number } | null = null;

  /** 불러온 모델에 메시(스킨)가 있는지 알려 화면에 이유를 보여 줄 수 있게 한다. */
  meshInfo = { meshes: 0, skinned: 0 };

  async load(url: string, nodes: RigNode[], mapping: Record<string, number>) {
    this.clearEmphasis();
    if (this.root) this.scene.remove(this.root);
    this.root = null;
    this.cubes.visible = false;
    this.head = null;
    this.camera.userData.placed = false;
    this.objs.clear();
    this.nodes = [];
    this.rest.clear();
    this.restPos.clear();
    this.restScale.clear();
    this.mixer = null;
    this.baseIndex = null;
    this.armDriven.clear();
    const gltf = await new GLTFLoader().loadAsync(url);
    if (this.disposed) return;
    this.root = gltf.scene;
    this.meshMaterials.clear();
    this.scene.add(this.root);
    const loaded: RigNode[] = [];
    for (const n of nodes) {
      const o = (await gltf.parser.getDependency("node", n.id)) as THREE.Object3D;
      this.objs.set(n.id, o);
      this.rest.set(n.id, o.quaternion.clone());
      this.restPos.set(n.id, o.position.clone());
      this.restScale.set(n.id, o.scale.clone());
      loaded.push(n);
    }
    this.nodes = loaded;
    this.clips = gltf.animations;
    this.mixer = new THREE.AnimationMixer(gltf.scene);
    this.setMapping(mapping, [...this.selected]);
    this.root.updateMatrixWorld(true);
    this.meshInfo = { meshes: 0, skinned: 0 };
    this.root.traverse((o) => {
      const m = o as THREE.SkinnedMesh;
      if (m.isMesh) {
        this.meshInfo.meshes++;
        if (m.isSkinnedMesh) this.meshInfo.skinned++;
        for (const mat of Array.isArray(m.material) ? m.material : [m.material]) {
          this.meshMaterials.set(mat, { opacity: mat.opacity, transparent: mat.transparent, depthWrite: mat.depthWrite });
        }
      }
    });
    const box = new THREE.Box3().setFromObject(this.root);
    for (const o of this.objs.values()) box.expandByPoint(o.getWorldPosition(new THREE.Vector3()));
    box.getCenter(this.center);
    this.radius = Math.max(box.getSize(new THREE.Vector3()).length() / 2, 0.02);
    this.configureView(mapping);
    // 리그 크기는 제각각(단위 cm 이거나 100배 스케일 부모)이라 클리핑 거리를 크기에 맞춘다.
    this.applyLimits();
    // 스킨 메시의 경계구는 바인드 자세 기준이라 포즈를 취하면 틀어져 메시가 사라질 수 있다.
    this.root.traverse((o) => {
      if ((o as THREE.Mesh).isMesh) o.frustumCulled = false;
    });
    this.refreshEmphasis();
    this.inferHead();
    this.setCameraMode(this.fixed, true);
    this.setLayers(this.layers);
    this.refreshGeometry();
  }

  private landmarks: { head?: THREE.Vector3; headObj?: THREE.Object3D; shoulders: THREE.Vector3[]; wrists: THREE.Vector3[]; hand?: THREE.Vector3 } = { shoulders: [], wrists: [] };

  /** 휴식(기준) 자세의 머리 위치·몸 축으로 눈(머리 시점 카메라) 위치를 추정한다. */
  private inferHead() {
    const { forward, right, up } = this.viewBasis;
    const lm = this.landmarks;
    const bounds = new THREE.Box3().setFromObject(this.root!);
    for (const o of this.objs.values()) bounds.expandByPoint(o.getWorldPosition(new THREE.Vector3()));
    let lo = Infinity;
    let hi = -Infinity;
    for (let i = 0; i < 8; i++) {
      const c = new THREE.Vector3(i & 1 ? bounds.max.x : bounds.min.x, i & 2 ? bounds.max.y : bounds.min.y, i & 4 ? bounds.max.z : bounds.min.z);
      lo = Math.min(lo, c.dot(up));
      hi = Math.max(hi, c.dot(up));
    }
    let headVerts: { top: number; front: number; side: number } | undefined;
    if (lm.head && lm.headObj) {
      const bones = new Set<THREE.Object3D>();
      lm.headObj.traverse((o) => bones.add(o));
      let top = -Infinity;
      let front = -Infinity;
      let sideLo = Infinity;
      let sideHi = -Infinity;
      const v = new THREE.Vector3();
      this.root!.traverse((o) => {
        const m = o as THREE.SkinnedMesh;
        if (!m.isSkinnedMesh || o.userData.preview) return;
        const idx = m.geometry.getAttribute("skinIndex");
        const wt = m.geometry.getAttribute("skinWeight");
        if (!idx || !wt) return;
        const mine = m.skeleton.bones.map((b) => bones.has(b));
        for (let i = 0; i < idx.count; i++) {
          let w = 0;
          for (let k = 0; k < 4; k++) if (mine[idx.getComponent(i, k)]) w += wt.getComponent(i, k);
          if (w < 0.5) continue;
          m.getVertexPosition(i, v);
          v.applyMatrix4(m.matrixWorld);
          top = Math.max(top, v.dot(up));
          front = Math.max(front, v.dot(forward));
          sideLo = Math.min(sideLo, v.dot(right));
          sideHi = Math.max(sideHi, v.dot(right));
        }
      });
      if (Number.isFinite(top)) headVerts = { top, front, side: (sideLo + sideHi) / 2 };
    }
    const wrists = lm.wrists.length ? lm.wrists : lm.hand ? [lm.hand] : [];
    const eye = inferEye(this.viewBasis, {
      bodyHeight: Math.max(hi - lo, this.radius),
      headBone: lm.head,
      headVerts,
      shoulders: lm.shoulders,
      handsCenter: wrists.length ? wrists.reduce((a, p) => a.add(p), new THREE.Vector3()).divideScalar(wrists.length) : this.center,
      radius: this.radius,
    });
    // 컨트롤 대상은 눈 앞쪽 가까운 점: 첫 드래그가 눈 구도에서 이어서 시작되게 한다.
    this.head = { eye, target: eye.clone().addScaledVector(forward, Math.max(this.radius * 0.5, cameraLimits(this.radius).minDistance * 2)) };
  }

  /** 스킨 가중치에서 팔(어깨 아래 상완~손가락) 비중이 큰 정점을 구분해 몸통·몸체만 반투명하게 보이게 한다(미리보기 전용). */
  private armRoots() {
    const nameOf = (o: THREE.Object3D) => o.name;
    const wrists = new Set<THREE.Object3D>();
    for (const [id, role] of this.roleOf) {
      const o = role === "wrist" ? this.objs.get(id) : undefined;
      if (o) wrists.add(o);
    }
    for (const n of this.nodes) {
      if (WRIST_NAME.test(boneLabel(n.name))) {
        const o = this.objs.get(n.id);
        if (o) wrists.add(o);
      }
    }
    const stop = /clav|collar|spine|chest|neck|pelvis|hips?|root|torso|scene|armature|trapezius|scapula/i;
    const upper = /upper.?arm|(?:^|[_.\s-])arm(?:$|[_.\s-])/i;
    const roots = new Set<THREE.Object3D>();
    for (const w of wrists) {
      let o = w;
      let named: THREE.Object3D | null = null;
      for (let i = 0; i < 4; i++) {
        const p = o.parent;
        if (!p || stop.test(nameOf(p)) || !this.isRig(p)) break;
        o = p;
        if (upper.test(nameOf(o)) && !/fore|lower/i.test(nameOf(o))) named = o;
      }
      // 상완 이름이 있으면 거기서, 없으면 손목에서 위로 두 단계(전완·상완)까지.
      if (named) roots.add(named);
      else {
        let r = w;
        for (let i = 0; i < 2; i++) {
          const p = r.parent;
          if (!p || stop.test(nameOf(p)) || !this.isRig(p)) break;
          r = p;
        }
        roots.add(r);
      }
    }
    return roots;
  }

  private isRig(o: THREE.Object3D) {
    for (const x of this.objs.values()) if (x === o) return true;
    return false;
  }

  private clearEmphasis() {
    for (const m of this.bodyMeshes) m.removeFromParent();
    for (const mat of this.bodyMaterials.keys()) mat.dispose();
    this.bodyMeshes = [];
    this.bodyMaterials.clear();
    this.emphasisSig = "";
    for (const mat of this.meshMaterials.keys()) this.passStyle(mat, null);
  }

  /** pass: 팔 가중치 ≥ 0.5 정점만 그리거나(arm), 나머지만 그린다(body). null 이면 원래 셰이더. */
  private passStyle(mat: THREE.Material, pass: "arm" | "body" | null) {
    const before = mat.userData.pass ?? null;
    mat.userData.pass = pass;
    mat.customProgramCacheKey = () => String(pass);
    mat.onBeforeCompile = (shader) => {
      if (!pass) return;
      shader.vertexShader = "attribute float armW;\nvarying float vArmW;\n" + shader.vertexShader.replace("#include <begin_vertex>", "#include <begin_vertex>\nvArmW = armW;");
      shader.fragmentShader =
        "varying float vArmW;\n" +
        shader.fragmentShader.replace("void main() {", `void main() {\n  if (vArmW ${pass === "arm" ? "<" : ">="} 0.5) discard;`);
    };
    if (before !== pass) mat.needsUpdate = true;
  }

  private refreshEmphasis() {
    if (!this.root) return;
    const roots = this.armRoots();
    const sig = [...roots].map((o) => o.id).sort().join(",");
    if (sig === this.emphasisSig) return;
    this.clearEmphasis();
    this.emphasisSig = sig;
    const inArm = (o: THREE.Object3D) => {
      for (let p: THREE.Object3D | null = o; p; p = p.parent) if (roots.has(p)) return true;
      return false;
    };
    const meshes: THREE.Mesh[] = [];
    this.root.traverse((o) => {
      if ((o as THREE.Mesh).isMesh && !o.userData.preview) meshes.push(o as THREE.Mesh);
    });
    for (const m of meshes) {
      const geo = m.geometry;
      const n = geo.getAttribute("position").count;
      const armW = new Float32Array(n).fill(1);
      const sk = m as THREE.SkinnedMesh;
      let arm = 0;
      if (roots.size && sk.isSkinnedMesh && geo.getAttribute("skinIndex")) {
        const idx = geo.getAttribute("skinIndex");
        const wt = geo.getAttribute("skinWeight");
        const mine = sk.skeleton.bones.map(inArm);
        for (let i = 0; i < n; i++) {
          let w = 0;
          for (let k = 0; k < 4; k++) if (mine[idx.getComponent(i, k)]) w += wt.getComponent(i, k);
          armW[i] = w;
          if (w >= 0.5) arm++;
        }
      }
      // 팔 가중치가 전혀 없거나 70% 이상이 팔이면(몸통 없는 손·팔 모델) 구분하지 않고 그대로 보인다.
      const split = arm > 0 && arm < n * 0.7;
      if (!split) armW.fill(1);
      geo.setAttribute("armW", new THREE.BufferAttribute(armW, 1));
      if (!split) continue;
      const mats = Array.isArray(m.material) ? m.material : [m.material];
      for (const mat of mats) this.passStyle(mat, "arm");
      const clones = mats.map((mat) => {
        const c = mat.clone();
        this.passStyle(c, "body");
        c.transparent = true;
        c.depthWrite = false;
        this.bodyMaterials.set(c, mat);
        return c;
      });
      const body = sk.isSkinnedMesh ? new THREE.SkinnedMesh(geo, Array.isArray(m.material) ? clones : clones[0]) : new THREE.Mesh(geo, Array.isArray(m.material) ? clones : clones[0]);
      if (sk.isSkinnedMesh) (body as THREE.SkinnedMesh).bind(sk.skeleton, sk.bindMatrix);
      body.position.copy(m.position);
      body.quaternion.copy(m.quaternion);
      body.scale.copy(m.scale);
      body.frustumCulled = false;
      body.renderOrder = 1;
      body.userData.preview = true;
      m.parent!.add(body);
      this.bodyMeshes.push(body);
    }
    this.setLayers(this.layers);
  }

  private configureView(mapping: Record<string, number>) {
    const position = (id?: number) => id == null ? undefined : this.objs.get(id)?.getWorldPosition(new THREE.Vector3());
    const landmark = (role: RegExp, side: RegExp) => position(this.nodes.find(({ name }) => role.test(boneLabel(name)) && side.test(boneLabel(name)))?.id);
    const leftSide = /(?:^|[_.\s-])(?:l|left)(?:$|[_.\s-])/i;
    const rightSide = /(?:^|[_.\s-])(?:r|right)(?:$|[_.\s-])/i;
    const shoulder = /(?:^|[_.\s-])(?:clavicle|shoulder)(?:$|[_.\s-])/i;
    const upperArm = /(?:^|[_.\s-])(?:upper[_.\s-]*arm|arm)(?:[_.\s-]+(?:[rl]|left|right|\d+))*$/i;
    const left = landmark(WRIST_NAME, leftSide);
    const right = landmark(WRIST_NAME, rightSide);
    const span = left && right ? right.clone().sub(left) : undefined;
    const headNode = this.nodes.find(({ name }) => /(?:^|[_.\s-])head(?:$|[_.\s-])/i.test(boneLabel(name)));
    const head = position(headNode?.id);
    const pelvis = position(this.nodes.find(({ name }) => /(?:^|[_.\s-])(?:pelvis|hips)(?:$|[_.\s-])/i.test(boneLabel(name)))?.id);
    const shoulders = [leftSide, rightSide].map((side) => landmark(upperArm, side) ?? landmark(shoulder, side)).filter((p): p is THREE.Vector3 => p != null);
    const wrists = [left, right].filter((p): p is THREE.Vector3 => p != null);
    const hand = position(mapping.wrist);
    const knuckle = position(mapping.middle1);
    const forward = head && pelvis && span
      ? head.clone().sub(pelvis).cross(span)
      : shoulders.length && wrists.length
      ? wrists.reduce((sum, p) => sum.add(p), new THREE.Vector3()).divideScalar(wrists.length)
        .sub(shoulders.reduce((sum, p) => sum.add(p), new THREE.Vector3()).divideScalar(shoulders.length))
      : hand && knuckle ? knuckle.sub(hand) : new THREE.Vector3(0, 0, -1);
    this.viewBasis = firstPersonBasis(forward, span);
    this.landmarks = { head, headObj: headNode ? this.objs.get(headNode.id) : undefined, shoulders, wrists, hand };
    this.camera.up.copy(this.viewBasis.up);
    // OrbitControls caches the camera up axis at construction time.
    this.controls.removeEventListener("change", this.clampPan);
    this.controls.removeEventListener("change", this.viewChanged);
    this.controls.dispose();
    this.controls = this.makeControls();

    const { right: x, up: y, forward: z } = this.viewBasis;
    this.ambient.position.copy(y);
    this.sun.target.position.copy(this.center);
    this.sun.position.copy(this.center).addScaledVector(x, 2).addScaledVector(y, 3).addScaledVector(z, -4);
    const height = Math.min(0, ...Array.from(this.objs.values(), (o) => o.getWorldPosition(new THREE.Vector3()).sub(this.center).dot(y)));
    this.guides.position.copy(this.center).addScaledVector(y, height - this.radius * 0.48);
    this.guides.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(x, y, z.clone().negate()));
    this.guides.scale.setScalar(this.radius);
    this.axes.scale.setScalar(0.65);
    this.guides.visible = this.layers.grid !== false;
  }

  private applyLimits() {
    const l = cameraLimits(this.radius);
    this.camera.near = l.near;
    this.camera.far = l.far;
    this.camera.updateProjectionMatrix();
    this.controls.minDistance = l.minDistance;
    this.controls.maxDistance = l.maxDistance;
  }

  /** 이동(팬)으로 모델에서 너무 멀어져 화면 밖으로 사라지는 것을 막는다. */
  private clampPan = () => {
    const l = cameraLimits(this.radius);
    const off = this.controls.target.clone().sub(this.center);
    if (off.length() > l.maxPan) {
      off.setLength(l.maxPan);
      const fixedTarget = this.center.clone().add(off);
      this.camera.position.add(fixedTarget.clone().sub(this.controls.target));
      this.controls.target.copy(fixedTarget);
    }
  };

  private handCache: { key: string; len: number | null } | null = null;
  /** 월드 좌표로 잰 손목→가운뎃손가락 끝마디 뼈 길이(월드 단위). 손 뼈를 못 찾으면 null. */
  private handWorld(): number | null {
    const ckey = `${this.objs.size}:${this.roleOf.size}:${this.root?.uuid ?? ""}`;
    if (this.handCache?.key === ckey) return this.handCache.len;
    const wrists = new Set<THREE.Object3D>();
    for (const [id, role] of this.roleOf) if (role === "wrist") { const o = this.objs.get(id); if (o) wrists.add(o); }
    let found: number | null = null;
    for (const want of ["middle3", "index3", "ring3", "pinky3"]) {
      for (const [id, role] of this.roleOf) {
        if (role !== want) continue;
        const tip = this.objs.get(id);
        let root: THREE.Object3D | null = tip?.parent ?? null;
        while (root && !wrists.has(root)) root = root.parent;
        if (!tip || !root) continue;
        const len = pathLengthWorld(tip, root);
        if (Number.isFinite(len) && len > 0) { found = len; break; }
      }
      if (found != null) break;
    }
    this.handCache = { key: ckey, len: found };
    return found;
  }
  /** 지금 모델의 단위 추정(직접 고른 값이 있으면 그것). */
  unitGuess(): UnitGuess {
    return estimateUnit(this.handWorld(), this.radius, this.layers.unitMpu ?? null);
  }

  setMapping(mapping: Record<string, number>, selected: string[], other: Record<string, number> = {}) {
    this.handCache = null;
    this.roleOf.clear();
    for (const [role, id] of Object.entries(other)) this.roleOf.set(id, role);
    for (const [role, id] of Object.entries(mapping)) this.roleOf.set(id, role);
    this.selected = new Set(selected);
    this.refreshEmphasis();
    this.refreshGeometry();
  }

  setHighlight(role: string | null) {
    this.highlight = role;
    this.refreshGeometry();
  }

  setLayers(l: Layers3D) {
    this.layers = l;
    const opacity = l.meshOpacity ?? 1;
    this.guides.visible = this.root != null && l.grid !== false;
    this.root?.traverse((o) => {
      if ((o as THREE.Mesh).isMesh) o.visible = l.mesh && opacity > 0;
    });
    for (const [mat, original] of this.meshMaterials) {
      const transparent = original.transparent || opacity < 1;
      if (transparent !== mat.transparent) mat.needsUpdate = true;
      mat.opacity = original.opacity * opacity;
      mat.transparent = transparent;
      mat.depthWrite = original.depthWrite && opacity === 1;
    }
    for (const [mat, base] of this.bodyMaterials) {
      mat.opacity = base.opacity * opacity * BODY_FACTOR;
      mat.depthWrite = false;
      mat.transparent = true;
    }
    if (this.bones) this.bones.visible = l.joints;
    if (this.knuckles) this.knuckles.visible = l.joints;
    this.overlayStyle();
    this.refreshGeometry();
    this.placeCubes();
  }

  /** 스킨 메시가 보이면 관절 표시를 옅고 작게 해서 메시가 가려지지 않게 한다. */
  private overlayStyle() {
    const opacity = this.layers.meshOpacity ?? 1;
    const skin = this.layers.mesh && opacity > 0 && this.meshInfo.skinned > 0;
    for (const m of [this.bones, this.knuckles]) {
      if (!m) continue;
      const mat = m.material as THREE.MeshStandardMaterial;
      mat.transparent = skin;
      mat.opacity = skin ? 1 - 0.65 * opacity : 1;
      mat.depthWrite = !skin;
      // 스킨 메시 안쪽에 있는 손가락 관절은 깊이 검사 때문에 가려져 엄지·검지 끝만 보일 수 있다: 메시 위에 겹쳐 그린다.
      mat.depthTest = !skin;
      mat.needsUpdate = true;
      m.renderOrder = skin ? 10 : 0;
    }
    for (const m of [this.lines, this.points]) {
      const mat = m.material as THREE.Material;
      mat.depthTest = !skin;
      m.renderOrder = skin ? 11 : 0;
      mat.needsUpdate = true;
    }
  }

  /**
   * 기준 큐브: 머리 시점 화면에 3×3(네 귀퉁이·네 변·가운데)으로 보이게 0.5m 앞에 놓은 5cm 선 큐브.
   * 머리 시점의 시야각·화면비를 따르고, 월드 좌표라 자유 카메라로 돌려 보면 손의 앞뒤를 견줄 수 있다.
   */
  private placeCubes() {
    this.cubes.visible = this.root != null && this.layers.cubes !== false;
    if (!this.cubes.visible) return;
    if (!this.cubes.children.length) {
      const box = new THREE.BoxGeometry(1, 1, 1);
      const edges = new THREE.EdgesGeometry(box);
      box.dispose();
      const side = new THREE.LineBasicMaterial({ color: 0x6f8494 });
      const middle = new THREE.LineBasicMaterial({ color: 0xdebd51 });
      for (let i = 0; i < 9; i++) this.cubes.add(new THREE.LineSegments(edges, i === 4 ? middle : side));
    }
    const { forward, right, up } = this.viewBasis;
    const mpu = this.unitGuess().mpu;
    const eye = this.head?.eye ?? this.center.clone().addScaledVector(forward, -this.radius * 3).addScaledVector(up, this.radius * 0.3);
    const depth = this.head ? 0.5 / mpu : this.radius * 3;
    const tall = Math.tan(THREE.MathUtils.degToRad(verticalFov(this.hfov, this.camera.aspect) / 2)) * depth;
    const centre = eye.clone().addScaledVector(forward, depth);
    const turn = new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(right, up, forward.clone().negate()));
    this.cubes.children.forEach((cube, i) => {
      const x = Math.floor(i / 3) - 1, y = (i % 3) - 1;
      cube.position.copy(centre).addScaledVector(right, x * tall * this.camera.aspect * 0.68).addScaledVector(up, y * tall * 0.68);
      cube.quaternion.copy(turn);
      cube.scale.setScalar(0.05 / mpu);
    });
  }

  /**
   * fixed=true 는 머리 시점(눈 높이에서 몸 정면을 평행하게 봄), false 는 자유 카메라 기본 구도.
   * 두 모드 모두 마우스로 조작할 수 있다. 이미 같은 모드면 force 없이는 카메라를 건드리지 않는다.
   */
  setCameraMode(fixed: boolean, force = false) {
    if (!force && fixed === this.fixed && this.camera.userData.placed) return;
    this.fixed = fixed;
    this.headLens = fixed;
    this.applyFov();
    this.camera.userData.placed = true;
    this.controls.enabled = true;
    if (fixed) {
      const { forward, up } = this.viewBasis;
      const head = this.head;
      const eye = head?.eye ?? this.center.clone().addScaledVector(forward, -this.radius * 3).addScaledVector(up, this.radius * 0.3);
      const target = head?.target ?? eye.clone().addScaledVector(forward, this.radius * 0.5);
      this.camera.up.copy(up);
      this.camera.position.copy(eye);
      this.controls.target.copy(target);
      this.camera.lookAt(target);
    } else {
      const target = this.center;
      const d = this.radius * 3.2;
      const { forward, right, up } = this.viewBasis;
      this.camera.up.copy(up);
      this.camera.position.copy(target).addScaledVector(forward, -d * 0.8).addScaledVector(right, d * 0.43).addScaledVector(up, d * 0.42);
      this.controls.target.copy(target);
      this.camera.lookAt(target);
    }
    this.controls.update();
    this.placeCubes();
    if (fixed && this.gizmo) this.revealWrist(0.7); // 머리 시점으로 바꾼 직후 손목이 화면 밖이면 자유 카메라로 돌려 핸들이 사라지지 않게 한다
  }

  /** 역할 → [x,y,z,w] 로컬 회전. null 이면 기준 자세로 복귀. */
  setPose(
    rotations: Record<string, number[]> | null,
    mapping: Record<string, number>,
    arm?: { info: ArmResult; frame: ArmFrame | null } | null,
  ) {
    this.setPoses([{ rotations, mapping, arm }]);
  }

  /** 양손: 손마다 회전·팔 자세를 한 번에 적용한다. 목록에 없는 손과 팔은 기준 자세. */
  setPoses(items: { rotations: Record<string, number[]> | null; mapping: Record<string, number>; arm?: { info: ArmResult; frame: ArmFrame | null } | null }[]) {
    if (this.dragging) return; // 기즈모로 돌리는 중에는 프레임 갱신이 돌린 모양을 덮어쓰지 않게 한다
    this.gizmo?.setSize(this.gizmoSize());
    if (this.baseIndex != null) this.stopBase();
    this.restoreArm();
    this.forearms.clear();
    this.arms = [];
    for (const [id, o] of this.objs) {
      if (this.driven.has(id)) {
        o.quaternion.copy(this.rest.get(id)!);
      }
    }
    this.driven.clear();
    for (const { rotations, mapping, arm } of items) this.applyPose(rotations, mapping, arm);
    this.applyPendingFingers();
    if (this.exact) {
      // 놓은 뒤 새 정확한 자세가 오기 전에는 옛 입력 기준의 자세에 지금 값과의 차이를 얹어 마지막 위치를 유지한다.
      const w = this.gizmoWrist == null ? null : this.objs.get(this.gizmoWrist);
      const f = this.follow;
      if (f && w) this.applyExactFollowing(w, f.mode, f.cur); else this.applyExact();
    } else this.applyPendingShift();
    this.refreshGeometry();
    if (this.gizmo && !this.dragging) this.revealWrist(0.8);
  }

  setPendingFingers(turns: { node: number; axis: Vec3; want: number; applied: number; limits: [number, number] }[]) {
    this.pendingFingers = turns.map((t) => ({ node: t.node, axis: new THREE.Vector3(...t.axis).normalize(), want: t.want, applied: t.applied, limits: t.limits }));
  }

  /** fingerfix.py 와 같은 방식: 부모 기준 hinge 축으로 (현재 회전의 앞에) 돌리되, 휴식 자세 대비 굽힘이 관절 범위를 넘지 않게 한다. */
  private applyPendingFingers() {
    for (const t of this.pendingFingers) {
      const o = this.objs.get(t.node);
      const rest = this.rest.get(t.node);
      if (!o || !rest) continue;
      // 서버가 더한 회전(축 둘레 applied도)을 먼저 정확히 되돌려 보정 전 원본 자세를 복원한다(회전벡터 투영값을 빼면 다른 축 성분이 있을 때 어긋난다).
      const orig = o.quaternion.clone().premultiply(new THREE.Quaternion().setFromAxisAngle(t.axis, (-t.applied * Math.PI) / 180));
      const dq = orig.clone().multiply(rest.clone().invert());
      const w = Math.max(-1, Math.min(1, dq.w));
      const angle = 2 * Math.acos(Math.abs(w));
      const sin = Math.sqrt(Math.max(1 - w * w, 0));
      const sign = w < 0 ? -1 : 1;
      const now = sin > 1e-9 ? (angle * (new THREE.Vector3(dq.x, dq.y, dq.z).multiplyScalar(sign / sin).dot(t.axis)) * 180) / Math.PI : 0;
      const extra = fingerPreviewExtra({ now, applied: 0, want: t.want, limits: t.limits });
      o.quaternion.copy(orig);
      if (Math.abs(extra) > 1e-9) o.quaternion.premultiply(new THREE.Quaternion().setFromAxisAngle(t.axis, (extra * Math.PI) / 180));
      this.driven.add(t.node);
    }
  }

  /** 아직 서버가 반영하지 못한 위치 보정만큼 손목(과 그 아래 손)을 옮긴다. 팔은 결과가 오면 따라온다. */
  private applyPendingShift() {
    const p = this.pendingShift;
    const o = p ? this.objs.get(p.node) : undefined;
    if (!p || !o?.parent) return;
    o.updateWorldMatrix(true, false);
    this.moveWrist(o, o.getWorldPosition(new THREE.Vector3()).add(p.d));
  }

  /** 이 손목을 움직이는 팔 본. 손이 별도 가지이면 branch 는 그 가지의 루트. */
  private armOf(wrist: THREE.Object3D): { upper: THREE.Object3D; fore: THREE.Object3D; branch?: THREE.Object3D } | undefined {
    const within = (top: THREE.Object3D) => { for (let p: THREE.Object3D | null = wrist; p; p = p.parent) if (p === top) return true; return false; };
    for (const a of this.arms) {
      const upper = this.objs.get(a.upper);
      const fore = this.objs.get(a.fore);
      if (!upper || !fore) continue;
      if (within(fore)) return { upper, fore };
      const branch = a.translation == null ? undefined : this.objs.get(a.translation);
      if (branch && within(branch)) return { upper, fore, branch };
    }
    return undefined;
  }

  /** 손목을 월드 위치 target 으로 보낸다. 팔이 있으면 팔이 따라가고, 없으면(손만 있는 리그) 손목을 옮긴다. */
  private moveWrist(wrist: THREE.Object3D, target: THREE.Vector3) {
    const arm = this.armOf(wrist);
    const moved = arm ? [arm.upper, arm.fore, arm.branch, wrist] : [wrist];
    for (const [id, o] of this.objs) if (moved.includes(o)) this.armDriven.add(id); // 다음 갱신에서 원래 자세로 돌려놓는다
    if (arm) followArm(arm.upper, arm.fore, wrist, target, arm.branch);
    else if (wrist.parent) {
      wrist.parent.updateWorldMatrix(true, false);
      wrist.position.copy(wrist.parent.worldToLocal(target.clone()));
      wrist.updateMatrixWorld(true);
    }
  }

  /** 손목(조작 핸들 중심)의 캔버스 안 화면 좌표(px)와 캔버스 크기. 카메라 뒤이면 null. */
  wristScreen(): { x: number; y: number; w: number; h: number } | null {
    const o = this.gizmoWrist == null ? null : this.objs.get(this.gizmoWrist);
    if (!o) return null;
    o.updateWorldMatrix(true, false);
    const p = o.getWorldPosition(new THREE.Vector3());
    if (p.clone().applyMatrix4(this.camera.matrixWorldInverse).z > 0) return null;
    const n = p.project(this.camera);
    const w = this.host.clientWidth;
    const h = this.host.clientHeight;
    return { x: ((n.x + 1) / 2) * w, y: ((1 - n.y) / 2) * h, w, h };
  }

  private forearmOf(wrist: THREE.Object3D): THREE.Object3D | undefined {
    for (const id of this.forearms) {
      const f = this.objs.get(id);
      for (let p = wrist.parent; f && p; p = p.parent) if (p === f) return f;
    }
    return undefined;
  }

  setMoveLimits(min: Vec3 | null, max: Vec3 | null, base: Vec3 | null) {
    this.moveMin = min;
    this.moveMax = max;
    this.moveBase = base ?? [0, 0, 0];
  }

  /** 끌어 옮긴 양 d(월드, 미터)를 이미 확인된 도달 범위 안으로 줄인다. 범위를 모르면 그대로. */
  /** 한계에 닿은 만큼(끄는 동안 이어서 끈 양)을 원점에서 덜어 내, 되돌릴 때 죽은 구간 없이 바로 줄어들게 한다. */
  private moveOff = new THREE.Vector3();
  /** 서버가 이 끌기 방향에 대해 확인해 준 실제 도달 이동(월드, 총 이동). 축별 범위(상자)보다 정확하다(서로 다른 축의 한계가 겹치는 비스듬한 이동). */
  private moveCap: Vec3 | null = null;
  setMoveCap(applied: Vec3 | null) { this.moveCap = applied; }
  /**
   * 끌어 옮긴 양 d(월드, 미터)를 이미 확인된 도달 범위 안으로 줄인다. 서버(reach.py)처럼 방향을 그대로 두고 **하나의 비율**만 곱한다
   * (축마다 따로 자르면 비스듬한 이동의 방향이 바뀐다). 범위를 모르면 그대로. commit=false 면 상태를 바꾸지 않는다.
   */
  private clampMove(d: THREE.Vector3, commit = true): { d: THREE.Vector3; hit: boolean } {
    const e = d.clone().sub(this.moveOff);
    let s = 1;
    (["x", "y", "z"] as const).forEach((k, i) => {
      const lo = Math.min(this.moveMin ? this.moveMin[i] - this.moveBase[i] : -Infinity, 0);
      const hi = Math.max(this.moveMax ? this.moveMax[i] - this.moveBase[i] : Infinity, 0);
      if (e[k] > hi + 1e-9) s = Math.min(s, hi / e[k]);
      else if (e[k] < lo - 1e-9) s = Math.min(s, lo / e[k]);
    });
    let out = e.clone().multiplyScalar(Math.max(0, s));
    if (this.moveCap) {
      const cap = new THREE.Vector3(...this.moveCap).sub(new THREE.Vector3(...this.moveBase));
      const c2 = cap.lengthSq();
      const t = c2 > 1e-12 ? out.dot(cap) / c2 : 0;
      if (t > 1 + 1e-9) { s *= 1 / t; out = out.clone().multiplyScalar(1 / t); }
    }
    const hit = s < 1 - 1e-9;
    if (hit && commit) this.moveOff.add(e.clone().sub(out));
    return { d: out, hit };
  }

  setPendingWristShift(node: number | null, delta: Vec3 | null) {
    this.pendingShift = node != null && delta && delta.some((v) => Math.abs(v) > 1e-9) ? { node, d: new THREE.Vector3(...delta) } : null;
  }

  private driven = new Set<number>();

  /** 손목 회전 기즈모를 켜거나(손목 본 노드 번호) 끈다(null). 회전은 월드 축이다. */
  setWristGizmo(wristId: number | null, mode: "rotate" | "translate" = "rotate") {
    const o = wristId == null ? null : this.objs.get(wristId);
    if (!o) {
      this.removeGizmo();
      return;
    }
    this.gizmoWrist = wristId;
    this.gizmoMode = mode;
    if (this.gizmo) {
      this.gizmo.setMode(mode);
      return;
    }
    const g = new TransformControls(this.camera, this.renderer.domElement);
    g.setMode(this.gizmoMode);
    g.setSpace("world");
    g.setSize(this.gizmoSize());
    const hover = g.pointerHover.bind(g);
    g.pointerHover = (pointer: { x: number; y: number } | null) => {
      hover(pointer as never);
      const dom = this.renderer.domElement;
      if (this.assistPlane && this.gizmoMode === "translate" && !g.dragging && pointer) {
        if (!g.axis && this.pxFromWrist(pointer) <= Hand3D.ASSIST_PX) { g.axis = this.assistPlane; dom.style.cursor = "move"; return; }
      }
      if (!g.dragging) dom.style.cursor = "";
    };
    this.scene.add(this.gizmoProxy, g.getHelper());
    g.attach(this.gizmoProxy);
    g.addEventListener("dragging-changed", (e) => {
      const on = !!(e as unknown as { value: boolean }).value;
      this.controls.enabled = !on;
      const wrist = this.gizmoWrist == null ? null : this.objs.get(this.gizmoWrist);
      if (on && wrist) {
        this.dragging = true;
        this.follow = null;
        this.onWristDragStart();
        const fo = this.forearmOf(wrist);
        this.dragFore = fo ? { obj: fo, local: fo.quaternion.clone() } : null;
        this.moveOff.set(0, 0, 0);
        this.dragFrom.copy(this.gizmoProxy.position);
        wrist.updateWorldMatrix(true, false);
        wrist.getWorldPosition(this.dragWorld);
        this.dragBase = { local: wrist.quaternion.clone(), parent: wrist.parent ? wrist.parent.getWorldQuaternion(new THREE.Quaternion()) : new THREE.Quaternion() };
        const arm = this.armOf(wrist);
        this.dragArm = [arm?.upper, arm?.fore, arm?.branch, wrist].flatMap((o) => (o ? [{ obj: o, q: o.quaternion.clone(), p: o.position.clone() }] : []));
      } else if (!on && this.dragging) {
        this.dragging = false;
        if (this.dragPreviewTimer) { clearTimeout(this.dragPreviewTimer); this.dragPreviewTimer = null; }
        // 놓는 순간의 마지막 입력으로 정확한 자세를 한 번 더 요청한다(확정 계산이 오기 전까지 이 자세를 보인다).
        if (this.lastDragInfo) this.onDragPreview(this.lastDragInfo);
        this.lastDragInfo = null;
        this.onWristDragEnd();
        const q = this.gizmoProxy.quaternion;
        this.dragBase = null;
        this.dragFore = null;
        if (this.dashLine) this.dashLine.visible = false;
        if (this.moveHit) { this.moveHit = false; this.onMoveLimit(false); }
        if (this.gizmoMode === "translate") {
          const d = this.clampMove(this.gizmoProxy.position.clone().sub(this.dragFrom), false).d;
          if (d.length() > 1e-6) this.onWristShift([d.x, d.y, d.z]);
        } else if (Math.abs(q.w) < 1 - 1e-9) this.onWristTurn([q.x, q.y, q.z, q.w]);
        this.gizmoProxy.quaternion.identity();
      }
    });
    g.addEventListener("objectChange", () => {
      const wrist = this.gizmoWrist == null ? null : this.objs.get(this.gizmoWrist);
      const base = this.dragBase;
      if (wrist && base && this.gizmoMode === "translate" && wrist.parent) {
        // 끄는 동안에도 손목이 기즈모를 따라 움직이는 것이 보이게 한다(확정은 놓을 때 서버가 계산).
        const asked = this.gizmoProxy.position.clone().sub(this.dragFrom);
        const { d, hit } = this.clampMove(asked);
        const target = this.dragWorld.clone().add(d);
        if (hit !== this.moveHit) { this.moveHit = hit; this.onMoveLimit(hit); }
        if (!this.dashLine) {
          this.dashLine = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]), new THREE.LineDashedMaterial({ color: 0xff9a1a, dashSize: 0.02, gapSize: 0.015, depthTest: false }));
          this.dashLine.renderOrder = 10;
          this.scene.add(this.dashLine);
        }
        // 검증 전 목표(핸들)와 지금 보이는 손목을 점선으로 잇는다
        this.dashLine.geometry.setFromPoints([target, this.dragWorld.clone().add(asked)]);
        this.dashLine.computeLineDistances();
        this.dashLine.visible = hit;
        for (const b of this.dragArm) { b.obj.quaternion.copy(b.q); b.obj.position.copy(b.p); }
        // 서버가 같은 이동으로 계산한 팔 자세가 오면 그것이 우선한다. 그 전에는 화면에서 2본 IK 로 팔이 손목을 따라간다.
        if (this.exact) this.applyExactFollowing(wrist, "translate", [d.x, d.y, d.z]);
        else this.moveWrist(wrist, target);
        this.lastDragInfo = { kind: "translate", delta: [d.x, d.y, d.z] };
        this.follow = { mode: "translate", cur: [d.x, d.y, d.z] };
        this.emitDragPreview(this.lastDragInfo);
        this.refreshGeometry();
        return;
      }
      if (!wrist || !base || this.gizmoMode !== "rotate") return;
      // 월드 회전 q 를 부모 기준 로컬 회전으로 바꿔 지금 보이는 손목에 바로 보여 준다(한계는 확정 후 서버가 적용).
      const q = this.gizmoProxy.quaternion;
      if (this.dragFore) {
        // 서버처럼 전완이 비틀기를 나눠 맡는 모양으로 미리 보여 준다(손목 방향은 요청대로).
        this.dragFore.obj.quaternion.copy(this.dragFore.local);
        wrist.quaternion.copy(base.local);
        this.applyShared(wrist, this.dragFore.obj, q.clone());
      } else wrist.quaternion.copy(base.parent.clone().invert().multiply(q).multiply(base.parent).multiply(base.local));
      if (this.exact) this.applyExactFollowing(wrist, "rotate", [q.x, q.y, q.z, q.w]);
      this.lastDragInfo = { kind: "rotate", q: [q.x, q.y, q.z, q.w] };
      this.follow = { mode: "rotate", cur: [q.x, q.y, q.z, q.w] };
      this.emitDragPreview(this.lastDragInfo);
      this.refreshGeometry();
    });
    this.gizmo = g;
    this.revealWrist(0.5);
  }

  /** 캔버스가 작을수록 핸들을 줄여, 손목 주변에 잡을 수 있는 여백을 남긴다. */
  private gizmoSize() {
    return Math.max(0.5, Math.min(0.9, this.host.clientHeight / 560));
  }

  /**
   * 손목(기즈모 중심)이 화면 가장자리에 치우쳐 핸들이 캔버스 밖으로 잘리면 카메라를 평행 이동해 손목을 화면 안쪽으로 옮긴다.
   * limit 은 화면 중심에서 가장자리까지를 1 로 본 허용 거리(0.5 = 안쪽 절반). 머리 시점은 눈이 고정이라 움직이지 않고,
   * 손목이 화면 밖에 있을 때만 자유 카메라로 바꾼다.
   */
  revealWrist(limit: number) {
    const o = this.gizmoWrist == null ? null : this.objs.get(this.gizmoWrist);
    if (!o) return;
    // 카메라를 방금 옮겼으면 행렬이 아직 갱신 전이라 투영 값이 엉뚱하게 나오므로 먼저 갱신한다.
    this.camera.updateMatrixWorld(true);
    this.camera.updateProjectionMatrix();
    o.updateWorldMatrix(true, false);
    const p = o.getWorldPosition(new THREE.Vector3());
    const ndc = p.clone().project(this.camera);
    // 카메라 뒤에 있으면 투영 좌표가 뒤집혀 화면 안처럼 보이므로 따로 확인한다.
    const behind = p.clone().applyMatrix4(this.camera.matrixWorldInverse).z > 0;
    const out = behind ? Infinity : Math.max(Math.abs(ndc.x), Math.abs(ndc.y));
    if (!behind && (ndc.z > 1 || out <= limit)) return;
    if (this.fixed) {
      if (!behind && out <= 0.7) return; // 머리 시점은 눈이 고정이라 화면 안쪽 70% 안에 있으면 그대로 두고, 가장자리나 카메라 뒤면 자유 카메라로 바꿔 손목을 가운데로 옮긴다
      this.setCameraMode(false, true);
      this.onCameraFree();
      this.onHeadBlocked(behind ? "손목이 머리 시점 카메라 뒤에 있어" : "손목이 머리 시점 화면 가장자리라 조작 핸들이 잘려");
    }
    // 카메라 평면 위에서 손목이 화면 중심에 오도록 카메라와 목표점을 같이 옮긴다.
    const look = this.controls.target.clone().sub(this.camera.position).normalize();
    const delta = p.clone().sub(this.controls.target);
    delta.addScaledVector(look, -delta.dot(look));
    this.camera.position.add(delta);
    this.controls.target.add(delta);
    this.controls.update();
  }

  /**
   * 서버가 아직 반영하지 못한 손목 보정을 서버와 비슷하게 나눠 얹는다: 전완 축 비틀기의 ROLL_SHARE(wristfix.py, 65%)는 전완이,
   * 나머지는 손목이 맡아 최종 손목 방향은 보정을 건 값 그대로다. 결과가 오면 포즈가 크게 튀지 않게 하려는 근사이다
   * (팔꿈치 스위블과 관절 한계는 서버만 안다).
   */
  private applyPendingTurn(wrist: THREE.Object3D, fore?: THREE.Object3D) {
    this.applyShared(wrist, fore, this.pending!.q);
  }

  /** 월드 회전 q 를 wrist 에 얹되, fore 가 있으면 전완 축 비틀기의 ROLL_SHARE 를 전완이 맡는다. */
  private applyShared(wrist: THREE.Object3D, fore: THREE.Object3D | undefined, q: THREE.Quaternion) {
    if (!fore || !wrist.parent) {
      this.addWorldTurn(wrist, q);
      return;
    }
    fore.updateWorldMatrix(true, false);
    wrist.updateWorldMatrix(true, false);
    const axis = wrist.getWorldPosition(new THREE.Vector3()).sub(fore.getWorldPosition(new THREE.Vector3()));
    if (axis.lengthSq() < 1e-12) {
      this.addWorldTurn(wrist, q);
      return;
    }
    axis.normalize();
    const w = Math.max(-1, Math.min(1, q.w));
    const angle = 2 * Math.acos(Math.abs(w));
    const sin = Math.sqrt(Math.max(1 - w * w, 0));
    const sign = w < 0 ? -1 : 1;
    const turnAxis = sin > 1e-9 ? new THREE.Vector3(q.x, q.y, q.z).multiplyScalar(sign / sin) : new THREE.Vector3(0, 1, 0);
    const twist = angle * turnAxis.dot(axis);
    const share = new THREE.Quaternion().setFromAxisAngle(axis, ROLL_SHARE * twist);
    this.addWorldTurn(fore, share);
    // 전완이 돌면서 손목도 함께 돌았으므로, 손목은 최종 방향이 q * 추적값이 되도록 나머지만 더한다
    fore.updateWorldMatrix(true, false);
    this.addWorldTurn(wrist, q.clone().multiply(share.clone().invert()));
  }

  /** 월드 축 회전을 본의 현재 자세 위에 얹는다(부모의 현재 회전 기준으로 로컬 값을 바꾼다). */
  private addWorldTurn(o: THREE.Object3D, turn: THREE.Quaternion) {
    o.parent?.updateWorldMatrix(true, false);
    const parent = o.parent ? o.parent.getWorldQuaternion(new THREE.Quaternion()) : new THREE.Quaternion();
    o.quaternion.copy(parent.clone().invert().multiply(turn).multiply(parent).multiply(o.quaternion));
  }

  /** 서버가 아직 반영하지 못한 손목 보정(월드 축 회전)을 화면에 임시로 얹는다. 없으면 null. */
  setPendingWristTurn(node: number | null, turn: Quat4 | null) {
    this.pending = node != null && turn ? { node, q: new THREE.Quaternion(...turn).normalize() } : null;
  }

  private followGizmo() {
    if (!this.gizmo || this.dragging || this.gizmoWrist == null) return;
    const o = this.objs.get(this.gizmoWrist);
    if (!o) return;
    o.updateWorldMatrix(true, false);
    o.getWorldPosition(this.gizmoProxy.position);
    this.gizmoProxy.quaternion.identity();
  }

  private removeGizmo() {
    this.gizmoWrist = null;
    this.dragging = false;
    this.dragBase = null;
    if (!this.gizmo) return;
    this.controls.enabled = true;
    this.gizmo.detach();
    this.scene.remove(this.gizmo.getHelper(), this.gizmoProxy);
    if (this.dashLine) { this.scene.remove(this.dashLine); this.dashLine.geometry.dispose(); this.dashLine = null; }
    this.gizmo.dispose();
    this.gizmo = null;
    if (this.assistRing) this.assistRing.visible = false;
  }

  private applyPose(
    rotations: Record<string, number[]> | null,
    mapping: Record<string, number>,
    arm?: { info: ArmResult; frame: ArmFrame | null } | null,
  ) {
    if (arm?.frame) {
      const fa = arm.info.nodes.find((n) => n.role === "forearm")?.node;
      if (fa != null) this.forearms.add(fa);
      const ua = arm.info.nodes.find((n) => n.role === "upperarm")?.node;
      if (fa != null && ua != null) this.arms.push({ upper: ua, fore: fa, translation: arm.info.translation_node });
      arm.info.nodes.forEach((n, i) => {
        const o = this.objs.get(n.node);
        const q = arm.frame!.q[i];
        if (o && q?.length === 4) {
          o.quaternion.set(q[0], q[1], q[2], q[3]);
          this.armDriven.add(n.node);
        }
      });
      const tn = arm.info.translation_node;
      const o = tn != null ? this.objs.get(tn) : null;
      if (o && arm.frame.t) {
        o.position.set(arm.frame.t[0], arm.frame.t[1], arm.frame.t[2]);
        this.armDriven.add(tn!);
      }
    }
    if (rotations)
      for (const [role, q] of Object.entries(rotations)) {
        const o = this.objs.get(mapping[role]);
        if (o && q.length === 4) {
          o.quaternion.set(q[0], q[1], q[2], q[3]);
          this.driven.add(mapping[role]);
          if (role === "wrist" && this.pending?.node === mapping[role] && !this.exact) {
            const fore = arm?.frame ? arm.info.nodes.find((n) => n.role === "forearm")?.node : undefined;
            this.applyPendingTurn(o, fore != null ? this.objs.get(fore) : undefined);
          }
        }
      }
  }

  private restoreArm() {
    for (const id of this.armDriven) {
      const o = this.objs.get(id);
      if (!o) continue;
      o.quaternion.copy(this.rest.get(id)!);
      o.position.copy(this.restPos.get(id)!);
    }
    this.armDriven.clear();
  }

  /** 화면에 실제로 반영된 상태를 숫자로 확인한다(시험·진단용): 매핑 본의 현재 회전과 스킨 메시 정점 위치. */
  diagnose(roles: string[], mapping: Record<string, number>) {
    this.root?.updateMatrixWorld(true);
    const rot: Record<string, number[]> = {};
    const fromRest: Record<string, number> = {}; // 기본(바인드) 자세에서 벗어난 각도(도)
    for (const r of roles) {
      const o = this.objs.get(mapping[r]);
      if (o) {
        rot[r] = o.quaternion.toArray();
        fromRest[r] = (o.quaternion.angleTo(this.rest.get(mapping[r])!) * 180) / Math.PI;
      }
    }
    let meshes = 0;
    let skinned = 0;
    let visible = 0;
    let vertices = 0;
    const sample: number[][] = [];
    const v = new THREE.Vector3();
    this.root?.traverse((o) => {
      const m = o as THREE.SkinnedMesh;
      if (!m.isMesh || m.userData.preview) return;
      meshes++;
      if (m.visible) visible++;
      const n = m.geometry.getAttribute("position").count;
      vertices += n;
      if (m.isSkinnedMesh) {
        skinned++;
        m.skeleton.update();
        for (let i = 0; i < n; i += Math.max(1, Math.floor(n / 400))) {
          m.getVertexPosition(i, v);
          v.applyMatrix4(m.matrixWorld);
          sample.push(v.toArray());
        }
      }
    });
    return { rot, fromRest, meshes, skinned, visible, vertices, sample };
  }

  resetPose() {
    this.stopBase();
    this.restoreArm();
    this.refreshGeometry();
  }

  private stopBase() {
    this.mixer?.stopAllAction();
    this.baseIndex = null;
    for (const [id, o] of this.objs) {
      o.quaternion.copy(this.rest.get(id)!);
      o.position.copy(this.restPos.get(id)!);
      o.scale.copy(this.restScale.get(id)!);
    }
  }

  /**
   * 기존 애니메이션(index)을 base 시각 t 로 재생한 뒤, 합성 트랙에 있는 노드의 로컬 회전만
   * 선형(최단 경로 SLERP) 보간 값으로 덮어쓴다. 다른 노드는 기존 동작 그대로.
   */
  setComposite(index: number, t: number, tracks: CompositeTrack[]) {
    const clip = this.clips[index];
    if (!clip || !this.mixer) return;
    if (this.baseIndex !== index) {
      this.stopBase();
      this.mixer.clipAction(clip).play();
      this.baseIndex = index;
    }
    this.mixer.setTime(Math.max(0, Math.min(t, clip.duration)));
    const a = new THREE.Quaternion();
    const b = new THREE.Quaternion();
    for (const tr of tracks) {
      const o = this.objs.get(tr.node);
      if (!o || !tr.times.length) continue;
      let i = 0;
      while (i < tr.times.length && tr.times[i] <= t) i++;
      if (i === 0) a.fromArray(tr.rotations[0]);
      else if (i === tr.times.length) a.fromArray(tr.rotations[i - 1]);
      else {
        a.fromArray(tr.rotations[i - 1]);
        b.fromArray(tr.rotations[i]);
        a.slerp(b, (t - tr.times[i - 1]) / (tr.times[i] - tr.times[i - 1]));
      }
      o.quaternion.copy(a);
    }
    this.refreshGeometry();
  }

  private refreshGeometry() {
    if (!this.root) return;
    this.root.updateMatrixWorld(true);
    const pos: number[] = [];
    const col: number[] = [];
    const ppos: number[] = [];
    const pcol: number[] = [];
    const tmp = new THREE.Vector3();
    const world = new Map<number, THREE.Vector3>();
    for (const n of this.nodes) {
      const o = this.objs.get(n.id);
      if (o) world.set(n.id, o.getWorldPosition(tmp.clone()));
    }
    const color = (id: number) => {
      const role = this.roleOf.get(id);
      if (role && role === this.highlight) return [1, 0.6, 0.1];
      if (role && this.selected.has(role)) return [0.05, 0.62, 0.55];
      if (role) return [0.2, 0.4, 0.8];
      return [0.55, 0.6, 0.65];
    };
    for (const n of this.nodes) {
      const p = world.get(n.id);
      if (!p) continue;
      const c = color(n.id);
      ppos.push(p.x, p.y, p.z);
      pcol.push(...c);
      if (n.parent != null && world.has(n.parent) && this.shortLink(world.get(n.parent)!, p)) {
        const q = world.get(n.parent)!;
        pos.push(q.x, q.y, q.z, p.x, p.y, p.z);
        col.push(...c, ...c);
      }
    }
    const set = (g: THREE.BufferGeometry, p: number[], c: number[]) => {
      g.setAttribute("position", new THREE.Float32BufferAttribute(p, 3));
      g.setAttribute("color", new THREE.Float32BufferAttribute(c, 3));
      g.computeBoundingSphere();
    };
    set(this.lines.geometry, pos, col);
    set(this.points.geometry, ppos, pcol);
    this.refreshSolids(world, color);
  }

  /** 루트·그룹 노드에서 뻗는 아주 긴 연결(뼈가 아님)은 그리지 않는다. */
  private shortLink(a: THREE.Vector3, b: THREE.Vector3) {
    return a.distanceTo(b) <= this.radius * 0.62;
  }

  private isFingerNode(id: number) {
    const role = this.roleOf.get(id);
    return isFingerRole(role);
  }

  private autoSphereWorld() {
    return this.radius * (this.layers.mesh && this.meshInfo.skinned > 0 ? 0.012 : 0.03);
  }

  /** 구의 월드 반지름: 사용자가 정한 mm 가 있으면 이 모델의 월드 단위로 환산한 값, 없으면 모델 크기 기준 자동값. */
  private sphereWorldRadius(finger: boolean) {
    const mm = finger ? this.layers.sphereFingerMm : this.layers.sphereOtherMm;
    return mm != null ? mmToWorld(mm, this.unitGuess().mpu) : this.autoSphereWorld();
  }

  /** 지금 모델에서 실제로 쓰이는 구 반지름(mm)과 자동값(mm). */
  sphereInfo() {
    const unit = this.unitGuess();
    const mpu = unit.mpu;
    const auto = worldToMm(this.autoSphereWorld(), mpu);
    return {
      autoMm: auto,
      unit,
      fingerMm: worldToMm(this.sphereWorldRadius(true), mpu),
      otherMm: worldToMm(this.sphereWorldRadius(false), mpu),
      /** 화면 시험용: 첫 구의 현재 인스턴스 스케일(월드). */
      firstScale: this.knuckles ? (() => { const m = new THREE.Matrix4(); this.knuckles!.getMatrixAt(0, m); return new THREE.Vector3().setFromMatrixScale(m).x; })() : 0,
    };
  }

  /** 뼈를 음영이 있는 입체 원뿔과 구로 그려 깊이와 비틀림이 보이게 한다. */
  private refreshSolids(world: Map<number, THREE.Vector3>, color: (id: number) => number[]) {
    const links = this.nodes.filter(
      (n) => n.parent != null && world.has(n.id) && world.has(n.parent) && this.shortLink(world.get(n.parent)!, world.get(n.id)!),
    );
    const count = Math.max(this.nodes.length, 1);
    if (!this.bones || this.solidCap !== count) {
      this.solidCap = count;
      for (const m of [this.bones, this.knuckles]) {
        if (m) {
          this.scene.remove(m);
          m.geometry.dispose();
          (m.material as THREE.Material).dispose();
        }
      }
      const cone = new THREE.ConeGeometry(1, 1, 12).translate(0, -0.5, 0); // 꼭대기 y=0(자식), 바닥 y=-1(부모)
      this.bones = new THREE.InstancedMesh(cone, new THREE.MeshStandardMaterial({ roughness: 0.55, metalness: 0.05 }), count);
      this.knuckles = new THREE.InstancedMesh(new THREE.SphereGeometry(1, 16, 12), new THREE.MeshStandardMaterial({ roughness: 0.4 }), count);
      for (const m of [this.bones, this.knuckles]) {
        m.frustumCulled = false;
        m.visible = this.layers.joints;
        this.scene.add(m);
      }
      this.overlayStyle();
    }
    const bones = this.bones;
    const knuckles = this.knuckles!;
    const dummy = new THREE.Object3D();
    const up = new THREE.Vector3(0, 1, 0);
    const c = new THREE.Color();
    bones.count = links.length;
    links.forEach((n, i) => {
      const a = world.get(n.parent!)!;
      const b = world.get(n.id)!;
      const dir = b.clone().sub(a);
      const len = dir.length();
      dummy.position.copy(b);
      dummy.quaternion.setFromUnitVectors(up, dir.lengthSq() > 1e-12 ? dir.normalize() : up);
      const r = Math.min(len * 0.16, this.radius * 0.045);
      dummy.scale.set(r, len, r);
      dummy.updateMatrix();
      bones.setMatrixAt(i, dummy.matrix);
      bones.setColorAt(i, c.setRGB(...(color(n.id) as [number, number, number])));
    });
    knuckles.count = this.nodes.length;
    this.nodes.forEach((n, i) => {
      const p = world.get(n.id);
      dummy.position.copy(p ?? new THREE.Vector3());
      const r = this.sphereWorldRadius(this.isFingerNode(n.id));
      dummy.scale.setScalar(p ? r : 0);
      dummy.quaternion.identity();
      dummy.updateMatrix();
      knuckles.setMatrixAt(i, dummy.matrix);
      knuckles.setColorAt(i, c.setRGB(...(color(n.id) as [number, number, number])));
    });
    for (const m of [bones, knuckles]) {
      m.instanceMatrix.needsUpdate = true;
      if (m.instanceColor) m.instanceColor.needsUpdate = true;
    }
  }

  private pick = (e: PointerEvent) => {
    const down = this.downAt;
    this.downAt = null;
    // 드래그(회전·이동)나 가운데·오른쪽 버튼은 관절 선택이 아니다.
    if (e.button !== 0 || !down || down.button !== 0 || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 4) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    let best: { id: number; d: number } | null = null;
    const v = new THREE.Vector3();
    for (const n of this.nodes) {
      const o = this.objs.get(n.id);
      if (!o) continue;
      o.getWorldPosition(v);
      v.project(this.camera);
      const dx = ((v.x + 1) / 2) * rect.width - (e.clientX - rect.left);
      const dy = ((1 - v.y) / 2) * rect.height - (e.clientY - rect.top);
      const d = Math.hypot(dx, dy);
      if (d < 12 && (!best || d < best.d)) best = { id: n.id, d };
    }
    this.onPick(best ? (this.roleOf.get(best.id) ?? null) : null);
  };

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    const dom = this.renderer.domElement;
    dom.removeEventListener("pointerdown", this.pointerDown, true);
    dom.removeEventListener("wheel", this.leaveHead, true);
    dom.removeEventListener("pointerup", this.pick);
    this.removeGizmo();
    this.controls.removeEventListener("change", this.clampPan);
    this.controls.dispose();
    this.grid.geometry.dispose();
    this.grid.material.dispose();
    this.axes.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
