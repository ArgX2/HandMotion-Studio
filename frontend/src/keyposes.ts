import type { AxesResult } from "./api";
import { FINGER_KO, type Finger } from "./logic";

/** 핵심 자세: 추적한 동작에서 멈추거나 꺾이는 자세만 남기고 그 사이를 속도 커브와 탄성으로 잇는다. */
export type Curve = number[] | Record<string, number[]> | "hold" | null;
export interface PoseKey {
  key: number;
  sample: number;
  seconds: number;
  to_next: Curve;
  label?: string;
  closed_percent?: Record<Finger, number>;
}
export interface KeyMotion {
  name: string;
  side: "Right" | "Left";
  fps: number;
  count: number;
  elastic: number;
  /** 손목 스냅 세기 0~2 */
  snap: number;
  /** 촬영된 잔움직임을 키 위에 얹는 양 0~2 */
  flow: number;
  tension: number;
  keys: { fingers: PoseKey[]; arm?: PoseKey[] };
  state: unknown;
  problems: string[];
  snaps: { frame: number; degrees: number; speed_kept: number; late_frames: number }[];
  frames: Record<string, number[]>[];
  nodes: Record<string, number[][]>;
  translations: Record<string, number[][]>;
}
export type KeyChange = Record<string, unknown> & { op: string };

/** 서버의 영어 자세 이름을 화면용으로. */
export function poseLabel(label = ""): string {
  const fixed: Record<string, string> = { "open hand": "편 손", fist: "주먹", "loose hand": "느슨한 손" };
  if (fixed[label]) return fixed[label];
  return label.endsWith(" out") ? `${label.slice(0, -4).split("+").map((f) => FINGER_KO[f] ?? f).join("·")} 폄` : label;
}

/** 지금 표본이 속한 키(그 시점에 도착했거나 막 지난 키)의 번호. */
export function keyAt(keys: PoseKey[], sample: number): number {
  let found = 0;
  for (const k of keys) if (k.sample <= sample) found = k.key;
  return found;
}

/** 한 자세로 묶여 유지되는 키인가: 함께 바뀐다. */
export const isHold = (k: PoseKey | undefined) => k?.to_next === "hold";

/** src/refine/keymotion.py 의 EASES 와 같은 값. */
const EASES: Record<string, number[]> = { soft: [0.42, 0, 0.58, 1], linear: [1 / 3, 1 / 3, 2 / 3, 2 / 3], accelerate: [0.6, 0, 0.9, 0.7], arrive: [0.1, 0.4, 0.3, 1], snap: [0.85, 0, 0.95, 0.4] };

/** 다음 자세까지의 커브를 고르는 목록의 값. 손가락별 커브는 촬영된 속도다. */
export function easeName(curve: Curve): string {
  if (curve === "hold") return "hold";
  if (!Array.isArray(curve)) return "filmed";
  return Object.keys(EASES).find((n) => EASES[n].every((v, i) => Math.abs(v - curve[i]) < 0.002)) ?? "custom";
}

/** 3D 화면이 쓰는 계산 결과에 핵심 자세 동작을 씌운다. 길이가 다르면(설정이 바뀜) null. */
export function withKeys(axes: AxesResult, motion: KeyMotion): AxesResult | null {
  if (axes.count !== motion.count || axes.both) return null;
  const arm = axes.arm;
  return {
    ...axes,
    frames: axes.frames.map((f, i) => ({ ...f, rotations: { ...f.rotations, ...motion.frames[i] }, missing: false })),
    ...(arm
      ? {
          arm: {
            ...arm,
            frames: arm.frames.map((f, i) => ({
              q: arm.nodes.map((n, j) => motion.nodes[n.node]?.[i] ?? f?.q[j] ?? [0, 0, 0, 1]),
              t: (arm.translation_node != null ? motion.translations[arm.translation_node]?.[i] : undefined) ?? f?.t ?? null,
            })),
          },
        }
      : {}),
  };
}
