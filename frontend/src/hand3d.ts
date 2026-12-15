import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { ArmFrame, ArmResult, CompositeTrack, RigNode } from "./api";

/** 리그 크기(반지름)에 맞춘 카메라 한계. 0.01배·100배 리그에서도 줌아웃 후 클리핑되지 않게 한다. */
export function cameraLimits(radius: number) {
  const r = Math.max(radius, 1e-6);
  return { near: r / 200, far: r * 120, minDistance: r * 0.05, maxDistance: r * 25, maxPan: r * 6 };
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
  meshOpacity?: number;
}

/** GLB 리그를 그리고 역할별 로컬 회전(XYZW)을 적용하는 Three.js 뷰어. */
export class Hand3D {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(40, 1, 0.001, 100);
  private controls: OrbitControls;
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
  private ambient = new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.6);
  private sun = new THREE.DirectionalLight(0xffffff, 1.4);
  private fixed = false;
  private raf = 0;
  private disposed = false;
  private layers: Layers3D = { mesh: true, joints: true };
  onPick: (role: string | null) => void = () => {};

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
    this.scene.add(this.guides);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = false;
    this.controls.addEventListener("change", this.clampPan);
    this.renderer.domElement.addEventListener("pointerdown", this.pick);
    const loop = () => {
      if (this.disposed) return;
      this.raf = requestAnimationFrame(loop);
      this.resize();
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
      this.camera.updateProjectionMatrix();
      if (this.fixed) this.fitView();
    }
  }

  /** 불러온 모델에 메시(스킨)가 있는지 알려 화면에 이유를 보여 줄 수 있게 한다. */
  meshInfo = { meshes: 0, skinned: 0 };

  async load(url: string, nodes: RigNode[], mapping: Record<string, number>) {
    if (this.root) this.scene.remove(this.root);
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
    this.setCameraMode(this.fixed);
    this.setLayers(this.layers);
    this.refreshGeometry();
  }

  private configureView(mapping: Record<string, number>) {
    const position = (id?: number) => id == null ? undefined : this.objs.get(id)?.getWorldPosition(new THREE.Vector3());
    const landmark = (role: RegExp, side: RegExp) => position(this.nodes.find(({ name }) => role.test(name) && side.test(name))?.id);
    const leftSide = /(?:^|[_.\s-])(?:l|left)(?:$|[_.\s-])/i;
    const rightSide = /(?:^|[_.\s-])(?:r|right)(?:$|[_.\s-])/i;
    const wrist = /(?:^|[_.\s-])(?:hand|wrist)(?:$|[_.\s-])/i;
    const shoulder = /(?:^|[_.\s-])(?:clavicle|shoulder)(?:$|[_.\s-])/i;
    const left = landmark(wrist, leftSide);
    const right = landmark(wrist, rightSide);
    const span = left && right ? right.clone().sub(left) : undefined;
    const head = position(this.nodes.find(({ name }) => /(?:^|[_.\s-])head(?:$|[_.\s-])/i.test(name))?.id);
    const pelvis = position(this.nodes.find(({ name }) => /(?:^|[_.\s-])pelvis(?:$|[_.\s-])/i.test(name))?.id);
    const shoulders = [landmark(shoulder, leftSide), landmark(shoulder, rightSide)].filter((p): p is THREE.Vector3 => p != null);
    const wrists = [left, right].filter((p): p is THREE.Vector3 => p != null);
    const hand = position(mapping.wrist);
    const knuckle = position(mapping.middle1);
    const forward = head && pelvis && span
      ? head.sub(pelvis).cross(span)
      : shoulders.length && wrists.length
      ? wrists.reduce((sum, p) => sum.add(p), new THREE.Vector3()).divideScalar(wrists.length)
        .sub(shoulders.reduce((sum, p) => sum.add(p), new THREE.Vector3()).divideScalar(shoulders.length))
      : hand && knuckle ? knuckle.sub(hand) : new THREE.Vector3(0, 0, -1);
    this.viewBasis = firstPersonBasis(forward, span);
    this.camera.up.copy(this.viewBasis.up);
    // OrbitControls caches the camera up axis at construction time.
    this.controls.removeEventListener("change", this.clampPan);
    this.controls.dispose();
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.addEventListener("change", this.clampPan);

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

  /** 모델에 맞춤: 현재 초점 모드의 기본 거리·방향으로 카메라를 되돌린다. */
  fitView() {
    this.setCameraMode(this.fixed);
  }

  setMapping(mapping: Record<string, number>, selected: string[], other: Record<string, number> = {}) {
    this.roleOf.clear();
    for (const [role, id] of Object.entries(other)) this.roleOf.set(id, role);
    for (const [role, id] of Object.entries(mapping)) this.roleOf.set(id, role);
    this.selected = new Set(selected);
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
    if (this.bones) this.bones.visible = l.joints;
    if (this.knuckles) this.knuckles.visible = l.joints;
    this.overlayStyle();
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

  private focus: "all" | "hand" = "all";
  private handCenter: THREE.Vector3 | null = null;

  /** 전체(양손·양팔 모두)와 추적 중인 손 확대 사이를 오간다. */
  setFocus(mode: "all" | "hand", wrists: number[] = []) {
    this.focus = mode;
    this.handCenter = null;
    if (mode === "hand" && wrists.length) {
      const c = new THREE.Vector3();
      let n = 0;
      this.root?.updateMatrixWorld(true);
      for (const id of wrists) {
        const o = this.objs.get(id);
        if (o) {
          c.add(o.getWorldPosition(new THREE.Vector3()));
          n++;
        }
      }
      if (n) this.handCenter = c.multiplyScalar(1 / n);
    }
    this.setCameraMode(this.fixed);
  }

  setCameraMode(fixed: boolean) {
    this.fixed = fixed;
    const zoom = this.focus === "hand" && this.handCenter;
    const target = zoom ? this.handCenter! : this.center;
    const d = this.radius * (zoom ? 1.1 : 3.2);
    if (fixed) {
      const { forward, up } = this.viewBasis;
      const distance = Math.min(this.radius * 25, d * Math.max(1, 0.7 / this.camera.aspect));
      this.camera.position.copy(target).addScaledVector(forward, -distance * 0.95).addScaledVector(up, distance * 0.31);
    } else {
      const { forward, right, up } = this.viewBasis;
      this.camera.position.copy(target).addScaledVector(forward, -d * 0.8).addScaledVector(right, d * 0.43).addScaledVector(up, d * 0.42);
    }
    this.controls.target.copy(target);
    this.controls.enabled = !fixed;
    this.camera.lookAt(target);
    this.controls.update();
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
    if (this.baseIndex != null) this.stopBase();
    this.restoreArm();
    for (const [id, o] of this.objs) {
      if (this.driven.has(id)) {
        o.quaternion.copy(this.rest.get(id)!);
      }
    }
    this.driven.clear();
    for (const { rotations, mapping, arm } of items) this.applyPose(rotations, mapping, arm);
    this.refreshGeometry();
  }

  private driven = new Set<number>();

  private applyPose(
    rotations: Record<string, number[]> | null,
    mapping: Record<string, number>,
    arm?: { info: ArmResult; frame: ArmFrame | null } | null,
  ) {
    if (arm?.frame) {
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
      if (!m.isMesh) return;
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
      const r = this.radius * (this.layers.mesh && this.meshInfo.skinned > 0 ? 0.012 : 0.03);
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
    this.renderer.domElement.removeEventListener("pointerdown", this.pick);
    this.controls.removeEventListener("change", this.clampPan);
    this.controls.dispose();
    this.grid.geometry.dispose();
    this.grid.material.dispose();
    this.axes.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
