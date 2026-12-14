import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { ArmFrame, ArmResult, CompositeTrack, RigNode } from "./api";

export interface Layers3D {
  mesh: boolean;
  joints: boolean;
}

/** GLB 리그를 그리고 역할별 로컬 회전(XYZW)을 적용하는 Three.js 뷰어. */
export class Hand3D {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(40, 1, 0.001, 100);
  private controls: OrbitControls;
  private root: THREE.Object3D | null = null;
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
  private fixed = false;
  private raf = 0;
  private disposed = false;
  private layers: Layers3D = { mesh: true, joints: true };
  onPick: (role: string | null) => void = () => {};

  constructor(private host: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    host.appendChild(this.renderer.domElement);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(1, 2, 3);
    this.scene.add(sun);
    this.lines.frustumCulled = false;
    this.points.frustumCulled = false;
    this.lines.visible = this.points.visible = false;
    this.scene.add(this.lines, this.points);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = false;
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
    }
  }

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
    const box = new THREE.Box3().setFromObject(this.root);
    for (const o of this.objs.values()) box.expandByPoint(o.getWorldPosition(new THREE.Vector3()));
    box.getCenter(this.center);
    this.radius = Math.max(box.getSize(new THREE.Vector3()).length() / 2, 0.02);
    // 리그 크기는 제각각(단위 cm 이거나 100배 스케일 부모)이라 클리핑 거리를 크기에 맞춘다.
    this.camera.near = this.radius / 500;
    this.camera.far = this.radius * 60;
    this.camera.updateProjectionMatrix();
    this.setCameraMode(this.fixed);
    this.setLayers(this.layers);
    this.refreshGeometry();
  }

  setMapping(mapping: Record<string, number>, selected: string[]) {
    this.roleOf.clear();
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
    this.root?.traverse((o) => {
      if ((o as THREE.Mesh).isMesh) o.visible = l.mesh;
    });
    if (this.bones) this.bones.visible = l.joints;
    if (this.knuckles) this.knuckles.visible = l.joints;
  }

  setCameraMode(fixed: boolean) {
    this.fixed = fixed;
    const d = this.radius * 3.2;
    if (fixed) {
      this.camera.position.copy(this.center).add(new THREE.Vector3(0.35, -0.55, 0.9).normalize().multiplyScalar(d));
      this.camera.up.set(0, 1, 0);
    } else {
      this.camera.position.copy(this.center).add(new THREE.Vector3(0.3, 0.2, 1).normalize().multiplyScalar(d));
    }
    this.controls.target.copy(this.center);
    this.controls.enabled = !fixed;
    this.camera.lookAt(this.center);
    this.controls.update();
  }

  /** 역할 → [x,y,z,w] 로컬 회전. null 이면 기준 자세로 복귀. */
  setPose(
    rotations: Record<string, number[]> | null,
    mapping: Record<string, number>,
    arm?: { info: ArmResult; frame: ArmFrame | null } | null,
  ) {
    if (this.baseIndex != null) this.stopBase();
    this.restoreArm();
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
        if (o && q.length === 4) o.quaternion.set(q[0], q[1], q[2], q[3]);
      }
    this.refreshGeometry();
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
    return a.distanceTo(b) <= this.radius * 0.5;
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
      const r = this.radius * 0.03;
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
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
