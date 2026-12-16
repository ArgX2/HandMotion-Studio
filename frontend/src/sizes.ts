/** 3D 화면의 관절 구(sphere) 크기: 사람이 이해하는 mm(반지름)와 모델의 월드 단위 사이의 환산과 안전 범위. */

/** 손가락 관절의 역할 이름: thumb1, index3, pinky2 처럼 손가락 이름 + 마디 번호(1~3). 손목·팔은 해당 없음. */
export const FINGER_ROLE = /^(thumb|index|middle|ring|pinky)[1-3]$/;
export const isFingerRole = (role: string | null | undefined): boolean => !!role && FINGER_ROLE.test(role);

export const SPHERE_MIN_MM = 1;
export const SPHERE_MAX_MM = 60;

/** 손목에서 가운뎃손가락 끝마디(DIP)까지 뼈 길이의 합(m): 사람 손의 기준 길이. 단위를 검증하는 데 쓴다. */
export const HAND_REF_M = 0.16;
/** 이 범위 안이면 사람(또는 조금 과장된 캐릭터) 손으로 본다. */
export const HAND_OK_M: [number, number] = [0.08, 0.3];

export type UnitSource = "manual" | "hand" | "radius";
export interface UnitGuess {
  /** 모델 월드 단위 하나가 몇 미터인가. */
  mpu: number;
  source: UnitSource;
  /** 이 단위로 본 손 길이(m). 손 뼈를 찾지 못했으면 null. */
  handM: number | null;
  /** 손 길이가 사람 크기 범위에 들어 믿을 만한가(직접 고른 단위는 항상 true). */
  confident: boolean;
}

/** 직접 고를 수 있는 단위. */
export const UNIT_CHOICES: { mpu: number; label: string }[] = [
  { mpu: 1, label: "미터 (1 = 1m)" },
  { mpu: 0.01, label: "센티미터 (1 = 1cm)" },
  { mpu: 0.001, label: "밀리미터 (1 = 1mm)" },
];

/**
 * 모델 월드 단위 하나가 몇 미터인가(미터가 아닌 단위의 리그가 있어 필요하다). 우선순위:
 *  1) 사용자가 직접 고른 단위.
 *  2) 검증한 리그 길이: 월드 좌표로 잰 손목→가운뎃손가락 뼈 길이가 사람 손(HAND_REF_M)이 되도록 10의 거듭제곱 단위를 고른다.
 *     (아마추어·부모 노드의 스케일은 월드 좌표에 이미 곱해져 있으므로 따로 보지 않는다.) glTF 규칙(미터)과 맞으면 1이 나온다.
 *  3) 손 뼈를 못 찾았을 때만 모델 반지름(바운딩 박스 대각선의 절반) 경계값으로 대충 추정한다. 이 경우 틀릴 수 있다.
 */
export function estimateUnit(handWorld: number | null, modelRadius: number, manual: number | null = null): UnitGuess {
  const hand = handWorld != null && Number.isFinite(handWorld) && handWorld > 0 ? handWorld : null;
  if (manual != null && Number.isFinite(manual) && manual > 0) return { mpu: manual, source: "manual", handM: hand != null ? hand * manual : null, confident: true };
  if (hand != null) {
    const exp = Math.min(0, Math.max(-3, Math.round(Math.log10(HAND_REF_M / hand))));
    const mpu = Math.pow(10, exp);
    const handM = hand * mpu;
    return { mpu, source: "hand", handM, confident: handM >= HAND_OK_M[0] && handM <= HAND_OK_M[1] };
  }
  const r = Number.isFinite(modelRadius) && modelRadius > 0 ? modelRadius : 1;
  return { mpu: r > 2000 ? 0.001 : r > 15 ? 0.01 : 1, source: "radius", handM: null, confident: false };
}

/** 예전 이름: 모델 반지름만으로 한 추정(손 뼈를 모를 때). */
export const metersPerUnit = (modelRadius: number): number => estimateUnit(null, modelRadius).mpu;

export const worldToMm = (world: number, mpu: number) => world * mpu * 1000;
export const mmToWorld = (mm: number, mpu: number) => mm / (mpu * 1000);

/** 안전 범위로 제한하고 0.1mm 단위로 맞춘다. 숫자가 아니면 null(자동 크기). */
export function clampSphereMm(v: unknown): number | null {
  if (typeof v !== "number" || !Number.isFinite(v)) return null;
  return Math.round(Math.min(SPHERE_MAX_MM, Math.max(SPHERE_MIN_MM, v)) * 10) / 10;
}

/** 입력 칸의 글자. 비었거나 숫자가 아니면 null(바뀌지 않음). */
export function parseSphereText(text: string): number | null {
  if (text.trim() === "") return null;
  return clampSphereMm(Number(text));
}

export interface SphereSizes {
  /** 손가락 관절 구의 반지름(mm). null 이면 자동 크기. */
  finger: number | null;
  /** 손가락 밖(팔·몸통 등) 관절 구의 반지름(mm). null 이면 자동 크기. */
  other: number | null;
  /** 직접 고른 단위(모델 단위 1개가 몇 m). null 이면 자동. */
  unit: number | null;
}

export const SPHERE_KEY = "handmotion.sphere-sizes.v1";

/** 저장된 값을 읽는다. 깨졌거나 범위 밖이면 범위 안으로 맞추고, 읽을 수 없으면 자동 크기. */
export function parseSphereSizes(raw: unknown): SphereSizes {
  let data: unknown = raw;
  if (typeof raw === "string") {
    try { data = JSON.parse(raw); } catch { data = null; }
  }
  const o = (data && typeof data === "object" && !Array.isArray(data) ? data : {}) as Record<string, unknown>;
  return { finger: clampSphereMm(o.finger), other: clampSphereMm(o.other), unit: parseUnit(o.unit) };
}

/** 저장된 단위 값: 고를 수 있는 단위 중 하나일 때만 받는다. */
export function parseUnit(v: unknown): number | null {
  return typeof v === "number" && UNIT_CHOICES.some((u) => u.mpu === v) ? v : null;
}
