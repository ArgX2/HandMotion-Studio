/** 3D 화면의 관절 구(sphere) 크기: 사람이 이해하는 mm(반지름)와 모델의 월드 단위 사이의 환산과 안전 범위. */

/** 손가락 관절의 역할 이름: thumb1, index3, pinky2 처럼 손가락 이름 + 마디 번호(1~3). 손목·팔은 해당 없음. */
export const FINGER_ROLE = /^(thumb|index|middle|ring|pinky)[1-3]$/;
export const isFingerRole = (role: string | null | undefined): boolean => !!role && FINGER_ROLE.test(role);

export const SPHERE_MIN_MM = 1;
export const SPHERE_MAX_MM = 60;

/**
 * 모델 월드 단위 하나가 몇 미터인가. glTF 는 미터가 규칙이지만 cm·mm 단위로 만든 리그가 있어,
 * 모델의 반지름(바운딩 박스 대각선의 절반, 월드 단위)으로 추정한다: 사람 크기 모델이면 약 1m 이내여야 한다.
 */
export function metersPerUnit(modelRadius: number): number {
  if (!Number.isFinite(modelRadius) || modelRadius <= 0) return 1;
  if (modelRadius > 2000) return 0.001; // mm 단위 리그
  if (modelRadius > 15) return 0.01; // cm 단위 리그
  return 1;
}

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
}

export const SPHERE_KEY = "handmotion.sphere-sizes.v1";

/** 저장된 값을 읽는다. 깨졌거나 범위 밖이면 범위 안으로 맞추고, 읽을 수 없으면 자동 크기. */
export function parseSphereSizes(raw: unknown): SphereSizes {
  let data: unknown = raw;
  if (typeof raw === "string") {
    try { data = JSON.parse(raw); } catch { data = null; }
  }
  const o = (data && typeof data === "object" && !Array.isArray(data) ? data : {}) as Record<string, unknown>;
  return { finger: clampSphereMm(o.finger), other: clampSphereMm(o.other) };
}
